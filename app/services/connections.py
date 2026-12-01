"""Database connections and importing query results as datasets (API side)."""

import functools
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import anyio
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import WorkspaceContext
from app.auth.permissions import Permission
from app.connectors.drivers import ConnectionSpec, QueryFailedError, test_connection
from app.connectors.egress import checked_address
from app.connectors.secrets import SecretBox
from app.connectors.sql import validate_query
from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError
from app.db.models import ConnectionKind, DataConnection, Dataset, DatasetStatus
from app.jobs.queue import enqueue
from app.services.audit import AuditLog

IMPORT_JOB = "dataset.import"
_DEFAULT_PORTS = {
    ConnectionKind.POSTGRES: 5432,
    ConnectionKind.MYSQL: 3306,
    ConnectionKind.SQLSERVER: 1433,
}


@dataclass(frozen=True, slots=True)
class ConnectionInput:
    name: str
    kind: ConnectionKind
    host: str
    port: int | None
    database: str
    username: str
    password: str | None
    options: dict[str, Any]


class ConnectionService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._settings = settings
        self._audit = AuditLog(session)

    async def list(self, context: WorkspaceContext) -> Sequence[DataConnection]:
        context.require(Permission.DATASETS_READ)
        statement = (
            select(DataConnection)
            .where(DataConnection.workspace_id == context.id)
            .order_by(DataConnection.name)
        )
        return (await self._session.execute(statement)).scalars().all()

    async def get(self, context: WorkspaceContext, connection_id: uuid.UUID) -> DataConnection:
        context.require(Permission.DATASETS_READ)
        connection = (
            await self._session.execute(
                select(DataConnection).where(
                    DataConnection.workspace_id == context.id, DataConnection.id == connection_id
                )
            )
        ).scalar_one_or_none()
        if connection is None:
            raise NotFoundError("Connection not found.")
        return connection

    async def create(self, context: WorkspaceContext, data: ConnectionInput) -> DataConnection:
        context.require(Permission.CONNECTIONS_MANAGE)
        if not data.password:
            raise BadRequestError("A password is required.")
        port = data.port or _DEFAULT_PORTS[data.kind]
        await self._check_egress(data.host, port)
        connection = DataConnection(
            workspace_id=context.id,
            name=data.name.strip(),
            kind=data.kind,
            host=data.host.strip(),
            port=port,
            database=data.database,
            username=data.username,
            password_encrypted=self._box().encrypt(data.password),
            options=data.options,
            created_by=context.user_id,
        )
        self._session.add(connection)
        await self._session.flush()
        self._audit.record_for(
            context, "connection.created", "connection", connection.id, _describe(connection)
        )
        await self._commit_unique()
        return connection

    async def update(
        self, context: WorkspaceContext, connection_id: uuid.UUID, changes: dict[str, Any]
    ) -> DataConnection:
        """Apply ``changes`` (only the fields sent). A password is replaced only if sent."""
        context.require(Permission.CONNECTIONS_MANAGE)
        connection = await self.get(context, connection_id)
        password = changes.pop("password", None)
        for field_name, value in changes.items():
            setattr(connection, field_name, value)
        if "host" in changes or "port" in changes:
            await self._check_egress(connection.host, connection.port)
        if password:
            connection.password_encrypted = self._box().encrypt(password)
        changed = sorted([*changes, *(["password"] if password else [])])
        self._audit.record_for(
            context, "connection.updated", "connection", connection.id, {"fields": changed}
        )
        await self._commit_unique()
        return connection

    async def delete(self, context: WorkspaceContext, connection_id: uuid.UUID) -> None:
        """Imported datasets keep their data but can no longer be refreshed."""
        context.require(Permission.CONNECTIONS_MANAGE)
        connection = await self.get(context, connection_id)
        self._audit.record_for(
            context, "connection.deleted", "connection", connection.id, _describe(connection)
        )
        await self._session.delete(connection)
        await self._session.commit()

    async def test(self, context: WorkspaceContext, connection_id: uuid.UUID) -> None:
        """Connect and run SELECT 1. Raises BadRequestError with the database's message."""
        context.require(Permission.CONNECTIONS_MANAGE)
        spec = await self.spec_for(await self.get(context, connection_id))
        try:
            await anyio.to_thread.run_sync(test_connection, spec)
        except QueryFailedError as exc:
            raise BadRequestError(str(exc)) from exc

    async def start_import(
        self, context: WorkspaceContext, connection_id: uuid.UUID, name: str, query: str
    ) -> Dataset:
        context.require(Permission.DATASETS_WRITE)
        sql = validate_query(query)
        connection = await self.get(context, connection_id)
        dataset = Dataset(
            id=uuid.uuid4(),
            workspace_id=context.id,
            name=name.strip()[:200],
            original_filename=f"{connection.name}.sql"[:255],
            content_type="application/sql",
            size_bytes=0,
            upload_group_id=uuid.uuid4(),
            original_storage_key=None,
            connection_id=connection.id,
            source_query=sql,
            created_by=context.user_id,
            status=DatasetStatus.PROCESSING,
        )
        self._session.add(dataset)
        enqueue(self._session, IMPORT_JOB, {"dataset_id": str(dataset.id)}, max_attempts=2)
        self._audit.record_for(
            context,
            "dataset.imported",
            "dataset",
            dataset.id,
            {"connection_id": str(connection.id), "query_chars": len(sql)},
        )
        await self._session.commit()
        return dataset

    async def refresh(self, context: WorkspaceContext, dataset: Dataset) -> Dataset:
        """Re-run an imported dataset's query; it shows ``processing`` until the new
        snapshot is ready (questions meanwhile cannot use it)."""
        context.require(Permission.DATASETS_WRITE)
        if dataset.source_query is None:
            raise BadRequestError("Only datasets imported from a connection can be refreshed.")
        if dataset.connection_id is None:
            raise BadRequestError("This dataset's connection was deleted; it can't be refreshed.")
        if dataset.status is DatasetStatus.PROCESSING:
            raise ConflictError("This dataset is already being processed.")
        dataset.status = DatasetStatus.PROCESSING
        dataset.error_message = None
        enqueue(self._session, IMPORT_JOB, {"dataset_id": str(dataset.id)}, max_attempts=2)
        self._audit.record_for(context, "dataset.refreshed", "dataset", dataset.id)
        await self._session.commit()
        return dataset

    async def spec_for(self, connection: DataConnection) -> ConnectionSpec:
        """Connection details with the decrypted password and an egress-checked address."""
        address = await self._check_egress(connection.host, connection.port)
        return ConnectionSpec(
            kind=connection.kind,
            address=address,
            port=connection.port,
            database=connection.database,
            username=connection.username,
            password=self._box().decrypt(connection.password_encrypted),
            connect_timeout_s=self._settings.connection_connect_timeout_s,
            query_timeout_s=self._settings.connection_query_timeout_s,
            options=connection.options,
        )

    async def _check_egress(self, host: str, port: int) -> str:
        return await anyio.to_thread.run_sync(
            functools.partial(
                checked_address,
                host,
                port,
                allowed_hosts=self._settings.connection_allowed_hosts,
                allowed_networks=self._settings.connection_allowed_networks,
            )
        )

    def _box(self) -> SecretBox:
        return SecretBox(self._settings.secrets_keys)

    async def _commit_unique(self) -> None:
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("A connection with that name already exists.") from exc


def _describe(connection: DataConnection) -> dict[str, Any]:
    """What the audit log records about a connection: never credentials."""
    return {
        "name": connection.name,
        "kind": connection.kind.value,
        "host": connection.host,
        "database": connection.database,
    }

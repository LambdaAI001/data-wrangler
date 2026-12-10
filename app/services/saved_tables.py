"""Tables Bella keeps for later questions in a conversation (``save_table`` in its code).

A saved table is the output of agent code, so it is treated like an upload: DuckDB reads
and rewrites it, it is profiled, and its columns are scanned for personal data by name, by
value (Presidio) and by lineage (the values of the personal-data columns of the datasets
it was computed from). Later answers mask its personal-data columns like any dataset's.

A table belongs to its conversation and is deleted with it, and with any dataset it was
computed from, so it never outlives data its owner removed. Saving a name again replaces
the table; each version has its own object, so a cached copy is never stale.
"""

import functools
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.datasets import TableNotSavedError
from app.core.config import Settings
from app.db.models import Conversation, SavedTable
from app.executor import TableFile
from app.infra.storage import ObjectStore
from app.privacy.detector import PiiDetector
from app.privacy.scan import scan_profile
from app.repositories.saved_tables import SavedTableRepository
from app.services.audit import AuditLog
from app.services.dataset_processing import PARQUET_CONTENT_TYPE
from app.services.ingestion import FileFormat, IngestionError, IngestionLimits, prepare_tables

logger = structlog.get_logger(__name__)


class SavedTableStore:
    """Worker side: checks, scans and stores the tables an answer saves."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStore,
        settings: Settings,
        detector: PiiDetector | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._storage = storage
        self._settings = settings
        self._detector = detector

    async def save(
        self,
        table: TableFile,
        *,
        workspace_id: uuid.UUID,
        conversation_id: uuid.UUID,
        user_message_id: uuid.UUID | None,
        sources: Collection[uuid.UUID],
        known: Mapping[str, str],
    ) -> SavedTable:
        """Keep ``table`` for the conversation, replacing one of the same name.

        ``sources`` are the datasets it was computed from; ``known`` maps the values of
        their personal-data columns to entity types (for the lineage scan). Raises
        :class:`TableNotSavedError` when the table is refused.
        """
        if self._settings.agent_saved_tables_max == 0:
            raise TableNotSavedError("Saving tables is turned off.")
        async with _temporary_directory() as workdir:
            received = workdir / "table.parquet"
            await anyio.Path(received).write_bytes(table.data)
            output = workdir / "out"
            output.mkdir()
            try:
                prepared = await anyio.to_thread.run_sync(
                    functools.partial(
                        prepare_tables,
                        received,
                        FileFormat.PARQUET,
                        output,
                        self._settings.profile_sample_rows,
                        self._limits(),
                    )
                )
            except IngestionError as exc:
                raise TableNotSavedError(str(exc)) from None
            result = prepared[0]
            await anyio.to_thread.run_sync(
                scan_profile, self._detector, result.parquet_path, result.profile, known
            )
            prefix = f"workspaces/{workspace_id}/conversations/{conversation_id}/tables"
            key = f"{prefix}/{uuid.uuid4()}.parquet"
            await self._storage.upload_file(key, result.parquet_path, PARQUET_CONTENT_TYPE)
            size = (await anyio.Path(result.parquet_path).stat()).st_size

        try:
            saved, replaced = await self._publish(
                table,
                workspace_id=workspace_id,
                conversation_id=conversation_id,
                user_message_id=user_message_id,
                sources=sources,
                key=key,
                size=size,
                row_count=result.row_count,
                column_count=result.column_count,
                profile=result.profile,
            )
        except BaseException:
            with anyio.CancelScope(shield=True):
                await _delete_quietly(self._storage, [key])
            raise
        await _delete_quietly(self._storage, [replaced] if replaced else [])
        logger.info(
            "table_saved",
            rows=saved.row_count,
            columns=saved.column_count,
            replaced=replaced is not None,
            personal_data=len(saved.personal_data),
        )
        return saved

    async def _publish(
        self,
        table: TableFile,
        *,
        workspace_id: uuid.UUID,
        conversation_id: uuid.UUID,
        user_message_id: uuid.UUID | None,
        sources: Collection[uuid.UUID],
        key: str,
        size: int,
        row_count: int,
        column_count: int,
        profile: dict[str, object],
    ) -> tuple[SavedTable, str | None]:
        """Insert or replace the row; returns it and the replaced version's object key."""
        limit = self._settings.agent_saved_tables_max
        async with self._session_factory() as session:
            # Locking the conversation serialises saves to it (the count and the name).
            locked = await session.execute(
                select(Conversation.id)
                .where(
                    Conversation.workspace_id == workspace_id, Conversation.id == conversation_id
                )
                .with_for_update()
            )
            if locked.scalar_one_or_none() is None:
                raise TableNotSavedError("The conversation no longer exists.")
            tables = SavedTableRepository(session)
            saved = await tables.by_name(workspace_id, conversation_id, table.name)
            replaced = saved.parquet_storage_key if saved is not None else None
            if saved is None:
                if await tables.count(workspace_id, conversation_id) >= limit:
                    raise TableNotSavedError(
                        f"This conversation already keeps {limit} tables, the most it can. "
                        "Save under the name of one it no longer needs to replace it."
                    )
                saved = SavedTable(
                    id=uuid.uuid4(),
                    workspace_id=workspace_id,
                    conversation_id=conversation_id,
                    name=table.name,
                )
                tables.add(saved)
            saved.description = table.description
            saved.parquet_storage_key = key
            saved.parquet_size_bytes = size
            saved.row_count = row_count
            saved.column_count = column_count
            saved.profile = dict(profile)
            saved.user_message_id = user_message_id
            await session.flush()
            if await tables.set_sources(workspace_id, saved.id, sources) < len(set(sources)):
                raise TableNotSavedError(
                    "A dataset it was computed from has been deleted, so it was not kept."
                )
            AuditLog(session).record(
                workspace_id=workspace_id,
                actor_id=None,
                action="saved_table.saved",
                resource_type="saved_table",
                resource_id=saved.id,
                details={
                    "conversation_id": str(conversation_id),
                    "name": saved.name,
                    "rows": row_count,
                    "columns": column_count,
                    "replaced": replaced is not None,
                    "personal_data": saved.personal_data,
                },
            )
            await session.commit()
        return saved, replaced

    def _limits(self) -> IngestionLimits:
        return IngestionLimits(
            duckdb_memory_limit=self._settings.duckdb_memory_limit,
            duckdb_threads=self._settings.duckdb_threads,
        )


async def delete_table_objects(storage: ObjectStore, tables: Sequence[SavedTable]) -> None:
    """Remove deleted tables' files (after the rows are gone: rows never point at missing
    files); a failure is logged, never raised."""
    await _delete_quietly(storage, [t.parquet_storage_key for t in tables])


async def _delete_quietly(storage: ObjectStore, keys: Sequence[str]) -> None:
    for key in keys:
        try:
            await storage.delete(key)
        except Exception:  # an orphaned object must not fail the caller
            logger.warning("storage_delete_failed", key=key, exc_info=True)


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    path = Path(
        await anyio.to_thread.run_sync(functools.partial(tempfile.mkdtemp, prefix="bella-table-"))
    )
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

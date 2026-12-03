"""Worker side of database imports: run the query and publish the result as a dataset."""

import functools
import shutil
import tempfile
import uuid
from pathlib import Path

import anyio
import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.connectors.drivers import QueryFailedError, query_batches
from app.connectors.writer import write_parquet
from app.core.config import Settings
from app.core.errors import AppError
from app.core.metrics import DATASETS
from app.db.models import DataConnection, Dataset, DatasetStatus, Job
from app.infra.storage import ObjectStore
from app.privacy.detector import PiiDetector
from app.privacy.scan import scan_if_enabled
from app.services.audit import AuditLog
from app.services.connections import ConnectionService
from app.services.dataset_processing import PARQUET_CONTENT_TYPE
from app.services.ingestion import profile_file

logger = structlog.get_logger(__name__)

_GENERIC_FAILURE = "The import could not be completed."
_BATCH_ROWS = 10_000


class DatasetImporter:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: ObjectStore,
        settings: Settings,
        detector: PiiDetector | None = None,
    ) -> None:
        """``detector`` marks personal-data columns in new profiles (see app.privacy)."""
        self._session_factory = session_factory
        self._storage = storage
        self._settings = settings
        self._detector = detector

    async def handle(self, job: Job) -> None:
        """Query problems (bad SQL, permissions, blocked host) fail the dataset at once;
        infrastructure errors retry, and the dataset fails on the last attempt."""
        dataset_id = uuid.UUID(job.payload["dataset_id"])
        try:
            await self.run(dataset_id)
        except (QueryFailedError, AppError) as exc:
            message = exc.message if isinstance(exc, AppError) else str(exc)
            await self.fail(dataset_id, message)
        except Exception:
            if job.attempts >= job.max_attempts:
                await self.fail(dataset_id, _GENERIC_FAILURE)
            raise

    async def abandoned(self, job: Job) -> None:
        await self.fail(uuid.UUID(job.payload["dataset_id"]), _GENERIC_FAILURE)

    async def run(self, dataset_id: uuid.UUID) -> None:
        async with self._session_factory() as session:
            dataset = await session.get(Dataset, dataset_id)
            if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
                return  # deleted, or finished by an earlier attempt
            connection = (
                await session.get(DataConnection, dataset.connection_id)
                if dataset.connection_id
                else None
            )
            if connection is None or dataset.source_query is None:
                raise QueryFailedError("The connection for this dataset no longer exists.")
            # Re-checks egress now: the host may resolve differently than when saved.
            spec = await ConnectionService(session, self._settings).spec_for(connection)
            query = dataset.source_query

        workdir = Path(await anyio.to_thread.run_sync(tempfile.mkdtemp))
        try:
            output = workdir / "import.parquet"
            batches = functools.partial(
                query_batches, spec, query, _BATCH_ROWS, self._settings.connection_max_rows
            )
            rows = await anyio.to_thread.run_sync(lambda: write_parquet(batches(), output, workdir))
            profile = await anyio.to_thread.run_sync(
                profile_file, output, self._settings.profile_sample_rows
            )
            await scan_if_enabled(self._detector, output, profile)
            # A new key per import: cached copies of the old snapshot are never stale.
            key = (
                f"workspaces/{dataset.workspace_id}/datasets/{dataset.upload_group_id}/"
                f"{dataset_id}-{uuid.uuid4().hex[:8]}.parquet"
            )
            await self._storage.upload_file(key, output, PARQUET_CONTENT_TYPE)
            size = (await anyio.Path(output).stat()).st_size
        finally:
            await anyio.to_thread.run_sync(
                functools.partial(shutil.rmtree, workdir, ignore_errors=True)
            )

        previous = await self._publish(dataset_id, key, size, profile)
        if previous == key:  # not published (deleted meanwhile)
            await self._storage.delete(key)
            return
        if previous:
            await self._storage.delete(previous)
        DATASETS.add(1, {"format": "database", "outcome": "ready"})
        logger.info("dataset_imported", dataset_id=str(dataset_id), rows=rows)

    async def _publish(
        self, dataset_id: uuid.UUID, key: str, size: int, profile: dict[str, object]
    ) -> str | None:
        """Point the dataset at the new snapshot. Returns the replaced key (None if none);
        returns ``key`` itself if the dataset was deleted or is no longer processing."""
        async with self._session_factory() as session:
            dataset = (
                await session.execute(
                    select(Dataset).where(Dataset.id == dataset_id).with_for_update()
                )
            ).scalar_one_or_none()
            if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
                return key
            previous = dataset.parquet_storage_key
            dataset.parquet_storage_key = key
            dataset.parquet_size_bytes = size
            dataset.row_count = int(str(profile["row_count"]))
            dataset.column_count = int(str(profile["column_count"]))
            dataset.profile = profile
            dataset.status = DatasetStatus.READY
            dataset.error_message = None
            AuditLog(session).record(
                workspace_id=dataset.workspace_id,
                actor_id=dataset.created_by,
                action="dataset.processed",
                resource_type="dataset",
                resource_id=dataset.id,
                details={"status": "ready", "rows": dataset.row_count},
            )
            await session.commit()
        return previous

    async def fail(self, dataset_id: uuid.UUID, message: str) -> None:
        async with self._session_factory() as session:
            dataset = (
                await session.execute(
                    select(Dataset).where(Dataset.id == dataset_id).with_for_update()
                )
            ).scalar_one_or_none()
            if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
                return
            # On a failed refresh the previous snapshot stays in storage and referenced, but
            # the dataset is marked failed so the user sees the problem; the agent only
            # uses ready datasets. A successful refresh makes it ready again.
            dataset.status = DatasetStatus.FAILED
            dataset.error_message = message[:2000]
            await session.commit()
        DATASETS.add(1, {"format": "database", "outcome": "failed"})

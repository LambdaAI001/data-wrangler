"""Worker side of uploads: convert the stored original into ready datasets."""

import functools
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
import structlog
from opentelemetry import trace
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.metrics import DATASETS
from app.db.models import Dataset, DatasetStatus, Job
from app.infra.storage import ObjectStore
from app.jobs.worker import PermanentJobError
from app.privacy.detector import PiiDetector
from app.privacy.scan import scan_if_enabled
from app.services.audit import AuditLog
from app.services.ingestion import (
    IngestionError,
    IngestionLimits,
    PreparedTable,
    format_of,
    prepare_tables,
)

logger = structlog.get_logger(__name__)

DATASET_JOB = "dataset.process"
PARQUET_CONTENT_TYPE = "application/vnd.apache.parquet"
_GENERIC_FAILURE = "The file could not be processed."


class DatasetProcessor:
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
        """Job handler. Unparseable files end as ``failed`` datasets; infrastructure errors
        raise, so the job is retried (and the dataset failed on the last attempt)."""
        dataset_id = uuid.UUID(job.payload["dataset_id"])
        try:
            await self.process(dataset_id)
        except Exception:
            if job.attempts >= job.max_attempts:
                await self.fail(dataset_id, _GENERIC_FAILURE)
            raise

    async def abandoned(self, job: Job) -> None:
        """The worker died on the last attempt; tell the user rather than leave it hanging."""
        await self.fail(uuid.UUID(job.payload["dataset_id"]), _GENERIC_FAILURE)

    async def process(self, dataset_id: uuid.UUID) -> None:
        async with self._session_factory() as session:
            dataset = await session.get(Dataset, dataset_id)
        if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
            logger.info("dataset_job_skipped", dataset_id=str(dataset_id))  # deleted or done
            return
        log = logger.bind(dataset_id=str(dataset_id))
        original_key = dataset.original_storage_key
        if original_key is None:  # imported datasets are processed by the import job
            raise PermanentJobError("Dataset has no uploaded file to process.")

        async with _temporary_directory() as workdir:
            file_format = format_of(dataset.original_filename)
            original = workdir / f"original.{file_format.value}"
            await self._storage.download_file(original_key, original)
            output = workdir / "out"
            output.mkdir()
            try:
                tables = await anyio.to_thread.run_sync(
                    functools.partial(
                        prepare_tables,
                        original,
                        file_format,
                        output,
                        self._settings.profile_sample_rows,
                        self._limits(),
                    )
                )
            except IngestionError as exc:
                log.info("dataset_unreadable", reason=str(exc))
                await self.fail(dataset_id, str(exc))
                DATASETS.add(1, {"format": file_format.value, "outcome": "unreadable"})
                return

            # Ids are derived from the dataset's, so a retried job overwrites its own
            # files instead of leaving orphans.
            ids = [dataset_id] + [
                uuid.uuid5(dataset_id, f"table-{n}") for n in range(1, len(tables))
            ]
            prefix = original_key.rsplit("/", 1)[0]
            keys = [f"{prefix}/{table_id}.parquet" for table_id in ids]
            sizes = []
            for table, key in zip(tables, keys, strict=True):
                await scan_if_enabled(self._detector, table.parquet_path, table.profile)
                await self._storage.upload_file(key, table.parquet_path, PARQUET_CONTENT_TYPE)
                sizes.append((await anyio.Path(table.parquet_path).stat()).st_size)

        if not await self._publish(dataset_id, tables, ids, keys, sizes):
            for key in keys:  # deleted while we worked
                await self._storage.delete(key)
            return
        log.info("dataset_ready", tables=len(tables), rows=tables[0].row_count)
        DATASETS.add(1, {"format": file_format.value, "outcome": "ready"})
        trace.get_current_span().set_attributes(
            {
                "bella.dataset.format": file_format.value,
                "bella.dataset.tables": len(tables),
                "bella.dataset.rows": tables[0].row_count,
                "bella.dataset.size_bytes": dataset.size_bytes,
            }
        )

    async def _publish(
        self,
        dataset_id: uuid.UUID,
        tables: list[PreparedTable],
        ids: list[uuid.UUID],
        keys: list[str],
        sizes: list[int],
    ) -> bool:
        async with self._session_factory() as session:
            dataset = (
                await session.execute(
                    select(Dataset).where(Dataset.id == dataset_id).with_for_update()
                )
            ).scalar_one_or_none()
            if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
                return False
            base_name = dataset.name
            for index, (table, table_id, key) in enumerate(zip(tables, ids, keys, strict=True)):
                target = dataset if index == 0 else _sibling(dataset, table_id)
                target.name = _table_name(base_name, table, len(tables))
                target.sheet_name = table.sheet_name
                target.parquet_storage_key = key
                target.parquet_size_bytes = sizes[index]
                target.row_count = table.row_count
                target.column_count = table.column_count
                target.profile = table.profile
                target.status = DatasetStatus.READY
                target.error_message = None
                if index:
                    session.add(target)
            AuditLog(session).record(
                workspace_id=dataset.workspace_id,
                actor_id=dataset.created_by,
                action="dataset.processed",
                resource_type="upload",
                resource_id=dataset.upload_group_id,
                details={"status": "ready", "dataset_ids": [str(i) for i in ids]},
            )
            await session.commit()
        return True

    async def fail(self, dataset_id: uuid.UUID, message: str) -> None:
        async with self._session_factory() as session:
            dataset = (
                await session.execute(
                    select(Dataset).where(Dataset.id == dataset_id).with_for_update()
                )
            ).scalar_one_or_none()
            if dataset is None or dataset.status is not DatasetStatus.PROCESSING:
                return
            dataset.status = DatasetStatus.FAILED
            dataset.error_message = message
            AuditLog(session).record(
                workspace_id=dataset.workspace_id,
                actor_id=dataset.created_by,
                action="dataset.processed",
                resource_type="upload",
                resource_id=dataset.upload_group_id,
                details={"status": "failed", "dataset_ids": [str(dataset_id)]},
            )
            await session.commit()

    def _limits(self) -> IngestionLimits:
        return IngestionLimits(
            xlsx_max_uncompressed_bytes=self._settings.max_xlsx_uncompressed_bytes,
            xlsx_max_entries=self._settings.max_xlsx_entries,
            duckdb_memory_limit=self._settings.duckdb_memory_limit,
            duckdb_threads=self._settings.duckdb_threads,
        )


def _sibling(dataset: Dataset, table_id: uuid.UUID) -> Dataset:
    """Another sheet of the same workbook: same upload, owner and original file."""
    return Dataset(
        id=table_id,
        workspace_id=dataset.workspace_id,
        original_filename=dataset.original_filename,
        content_type=dataset.content_type,
        size_bytes=dataset.size_bytes,
        upload_group_id=dataset.upload_group_id,
        original_storage_key=dataset.original_storage_key,
        created_by=dataset.created_by,
    )


def _table_name(base_name: str, table: PreparedTable, table_count: int) -> str:
    if table.sheet_name is None or (table_count == 1 and table.sheet_name.lower() == "sheet1"):
        return base_name
    return f"{base_name} - {table.sheet_name}"[:255]


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    path = Path(await anyio.to_thread.run_sync(tempfile.mkdtemp))
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

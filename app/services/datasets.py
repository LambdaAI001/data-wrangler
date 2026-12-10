"""Dataset upload, listing and deletion. Conversion happens in workers (dataset_processing)."""

import re
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO, Protocol

import anyio
import structlog

from app.core.config import Settings
from app.core.errors import NotFoundError, PayloadTooLargeError
from app.db.models import Dataset, DatasetStatus
from app.infra.storage import ObjectStore
from app.jobs.queue import JobScheduler
from app.services.audit import AuditTrail
from app.services.dataset_processing import DATASET_JOB
from app.services.ingestion import FileFormat, check_content, validate_upload
from app.services.workspaces import WorkspaceContext

logger = structlog.get_logger(__name__)

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class IncomingFile(Protocol):
    """An uploaded file, as provided by Starlette's ``UploadFile``."""

    @property
    def filename(self) -> str | None: ...

    @property
    def content_type(self) -> str | None: ...

    @property
    def size(self) -> int | None: ...

    @property
    def file(self) -> BinaryIO: ...

    async def read(self, size: int = -1) -> bytes: ...

    async def seek(self, offset: int) -> None: ...


class DatasetRecords(Protocol):
    def add(self, dataset: Dataset) -> None: ...

    async def get(self, workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> Dataset | None: ...

    async def list(
        self,
        workspace_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
        status: DatasetStatus | None = None,
        ids: Sequence[uuid.UUID] | None = None,
    ) -> Sequence[Dataset]: ...

    async def count(self, workspace_id: uuid.UUID) -> int: ...

    async def count_sharing_original(self, workspace_id: uuid.UUID, original_key: str) -> int: ...

    async def delete(self, dataset: Dataset) -> None: ...

    async def delete_saved_tables_from(
        self, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> Sequence[str]:
        """Delete the tables Bella saved from this dataset; returns their object keys."""
        ...


class Transaction(Protocol):
    async def commit(self) -> None: ...

    async def rollback(self) -> None: ...


class DatasetService:
    def __init__(
        self,
        records: DatasetRecords,
        storage: ObjectStore,
        transaction: Transaction,
        settings: Settings,
        audit: AuditTrail,
        jobs: JobScheduler,
    ) -> None:
        self._records = records
        self._storage = storage
        self._transaction = transaction
        self._settings = settings
        self._audit = audit
        self._jobs = jobs

    async def upload(
        self, workspace: WorkspaceContext, file: IncomingFile, name: str | None = None
    ) -> tuple[uuid.UUID, list[Dataset]]:
        """Validate and store the original, then queue it for processing.

        Returns at once with one Dataset in status ``processing``. A worker converts it
        (an Excel workbook becomes one dataset per sheet) and sets ``ready`` or ``failed``.
        """
        # Drop client-supplied directories and control characters.
        filename = _CONTROL_CHARS.sub("", Path(file.filename or "").name)
        size = file.size if file.size is not None else await _measure(file)
        file_format, extension = validate_upload(
            filename, file.content_type, size, self._settings.max_upload_bytes
        )
        if file_format is FileFormat.XLSX and size > self._settings.max_xlsx_upload_bytes:
            # Workbooks are parsed in memory, unlike CSV, JSON and Parquet.
            raise PayloadTooLargeError(
                "Excel files this large are not supported; export the sheet as CSV.",
                details={"max_bytes": self._settings.max_xlsx_upload_bytes},
            )
        head, tail = await anyio.to_thread.run_sync(_head_and_tail, file.file)
        check_content(head, tail, file_format, extension)
        content_type = (file.content_type or "application/octet-stream").split(";")[0].strip()

        group_id = uuid.uuid4()
        original_key = f"workspaces/{workspace.id}/datasets/{group_id}/original{extension}"
        dataset = Dataset(
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            name=(name or Path(filename).stem or filename)[:200],
            original_filename=filename[:255],
            content_type=content_type,
            size_bytes=size,
            upload_group_id=group_id,
            original_storage_key=original_key,
            created_by=workspace.user_id,
            status=DatasetStatus.PROCESSING,
        )
        stored = False
        try:
            await file.seek(0)
            await self._storage.upload_stream(original_key, file, content_type)
            stored = True
            self._records.add(dataset)
            # Same transaction as the row: the job exists exactly when the dataset does.
            self._jobs.enqueue(
                DATASET_JOB,
                {"dataset_id": str(dataset.id)},
                max_attempts=self._settings.dataset_job_max_attempts,
            )
            self._audit.record(
                workspace_id=workspace.id,
                actor_id=workspace.user_id,
                action="dataset.uploaded",
                resource_type="upload",
                resource_id=group_id,
                details={
                    "filename": filename,
                    "size_bytes": size,
                    "format": file_format.value,
                    "dataset_ids": [str(dataset.id)],
                },
            )
            await self._transaction.commit()
        except BaseException:
            await self._transaction.rollback()
            if stored:
                with anyio.CancelScope(shield=True):
                    await self._delete_objects([original_key])
            raise

        logger.info(
            "dataset_uploaded",
            upload_group_id=str(group_id),
            format=file_format.value,
            size_bytes=size,
        )
        return group_id, [dataset]

    async def list(
        self, workspace: WorkspaceContext, *, limit: int, offset: int
    ) -> tuple[Sequence[Dataset], int]:
        items = await self._records.list(workspace.id, limit=limit, offset=offset)
        return items, await self._records.count(workspace.id)

    async def get(self, workspace: WorkspaceContext, dataset_id: uuid.UUID) -> Dataset:
        dataset = await self._records.get(workspace.id, dataset_id)
        if dataset is None:
            raise NotFoundError("Dataset not found.")
        return dataset

    async def delete(self, workspace: WorkspaceContext, dataset_id: uuid.UUID) -> None:
        """Delete the row first, then its objects: rows never point at missing files.

        Tables Bella saved from the dataset in conversations go with it, so none keeps
        data its owner removed.
        """
        dataset = await self.get(workspace, dataset_id)
        keys = [dataset.parquet_storage_key] if dataset.parquet_storage_key else []
        original_key = dataset.original_storage_key
        derived = await self._records.delete_saved_tables_from(workspace.id, dataset_id)
        keys.extend(derived)
        await self._records.delete(dataset)
        self._audit.record(
            workspace_id=workspace.id,
            actor_id=workspace.user_id,
            action="dataset.deleted",
            resource_type="dataset",
            resource_id=dataset_id,
            details={"name": dataset.name, "saved_tables": len(derived)},
        )
        await self._transaction.commit()

        # Excel sheets share one original; it goes with the last of them. Imported
        # datasets have no original file.
        if original_key and not await self._records.count_sharing_original(
            workspace.id, original_key
        ):
            keys.append(original_key)
        await self._delete_objects(keys)
        logger.info("dataset_deleted", dataset_id=str(dataset_id))

    async def _delete_objects(self, keys: Sequence[str]) -> None:
        for key in keys:
            try:
                await self._storage.delete(key)
            except Exception:  # an orphaned object must not fail the request
                logger.warning("storage_delete_failed", key=key, exc_info=True)


def _head_and_tail(handle: BinaryIO) -> tuple[bytes, bytes]:
    handle.seek(0)
    head = handle.read(64 * 1024)
    handle.seek(0, 2)
    handle.seek(max(handle.tell() - 4, 0))
    tail = handle.read(4)
    handle.seek(0)
    return head, tail


async def _measure(file: IncomingFile) -> int:
    def size_of(handle: BinaryIO) -> int:
        handle.seek(0, 2)
        return handle.tell()

    return await anyio.to_thread.run_sync(size_of, file.file)

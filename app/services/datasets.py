"""Dataset upload, listing and deletion.

Phase 1 converts uploads inside the request (in a worker thread). Phase 3 moves the
conversion to background workers, which is why datasets carry a status.
"""

import functools
import re
import shutil
import tempfile
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import BinaryIO, Protocol

import anyio
import structlog

from app.core.config import Settings
from app.core.errors import NotFoundError
from app.db.models import Dataset, DatasetStatus
from app.infra.storage import ObjectStore
from app.services.audit import AuditTrail
from app.services.ingestion import (
    FileFormat,
    IngestionError,
    PreparedTable,
    check_content,
    prepare_tables,
    validate_upload,
)
from app.services.workspaces import WorkspaceContext

logger = structlog.get_logger(__name__)

PARQUET_CONTENT_TYPE = "application/vnd.apache.parquet"
_GENERIC_FAILURE = "The file could not be processed."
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
    ) -> None:
        self._records = records
        self._storage = storage
        self._transaction = transaction
        self._settings = settings
        self._audit = audit

    async def upload(
        self, workspace: WorkspaceContext, file: IncomingFile, name: str | None = None
    ) -> tuple[uuid.UUID, list[Dataset]]:
        """Store the original, convert it to Parquet and record one Dataset per table.

        A file that cannot be parsed still produces a Dataset, with status ``failed`` and a
        user-safe error message, so the user can see what happened to their upload.
        """
        # Drop client-supplied directories and control characters.
        filename = _CONTROL_CHARS.sub("", Path(file.filename or "").name)
        size = file.size if file.size is not None else await _measure(file)
        file_format, extension = validate_upload(
            filename, file.content_type, size, self._settings.max_upload_bytes
        )
        head, tail = await anyio.to_thread.run_sync(_head_and_tail, file.file)
        check_content(head, tail, file_format, extension)
        content_type = (file.content_type or "application/octet-stream").split(";")[0].strip()

        group_id = uuid.uuid4()
        prefix = f"workspaces/{workspace.id}/datasets/{group_id}"
        original_key = f"{prefix}/original{extension}"
        base_name = (name or Path(filename).stem or filename)[:200]

        def new_dataset(**fields: object) -> Dataset:
            return Dataset(
                workspace_id=workspace.id,
                original_filename=filename[:255],
                content_type=content_type,
                size_bytes=size,
                upload_group_id=group_id,
                original_storage_key=original_key,
                created_by=workspace.user_id,
                **fields,
            )

        uploaded: list[str] = []
        try:
            await file.seek(0)
            await self._storage.upload_stream(original_key, file, content_type)
            uploaded.append(original_key)

            async with _temporary_directory() as workdir:
                try:
                    tables = await self._convert(file, file_format, workdir)
                except IngestionError as exc:
                    datasets = [
                        new_dataset(
                            id=uuid.uuid4(),
                            name=base_name,
                            status=DatasetStatus.FAILED,
                            error_message=str(exc),
                        )
                    ]
                else:
                    datasets = []
                    for table in tables:
                        dataset_id = uuid.uuid4()
                        parquet_key = f"{prefix}/{dataset_id}.parquet"
                        await self._storage.upload_file(
                            parquet_key, table.parquet_path, PARQUET_CONTENT_TYPE
                        )
                        uploaded.append(parquet_key)
                        datasets.append(
                            new_dataset(
                                id=dataset_id,
                                name=_table_name(base_name, table, len(tables)),
                                sheet_name=table.sheet_name,
                                parquet_storage_key=parquet_key,
                                row_count=table.row_count,
                                column_count=table.column_count,
                                profile=table.profile,
                                status=DatasetStatus.READY,
                            )
                        )

            for dataset in datasets:
                self._records.add(dataset)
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
                    "status": datasets[0].status.value,
                    "dataset_ids": [str(d.id) for d in datasets],
                },
            )
            await self._transaction.commit()
        except BaseException:
            await self._transaction.rollback()
            with anyio.CancelScope(shield=True):
                await self._delete_objects(uploaded)
            raise

        logger.info(
            "dataset_uploaded",
            upload_group_id=str(group_id),
            format=file_format.value,
            size_bytes=size,
            tables=len(datasets),
            status=datasets[0].status.value,
        )
        return group_id, datasets

    async def _convert(
        self, file: IncomingFile, file_format: FileFormat, workdir: Path
    ) -> list[PreparedTable]:
        await file.seek(0)
        try:
            return await anyio.to_thread.run_sync(
                functools.partial(
                    prepare_tables,
                    file.file,
                    file_format,
                    workdir,
                    self._settings.profile_sample_rows,
                    xlsx_max_uncompressed_bytes=self._settings.max_xlsx_uncompressed_bytes,
                    xlsx_max_entries=self._settings.max_xlsx_entries,
                )
            )
        except IngestionError:
            raise
        except Exception as exc:
            # An unexpected parser failure is recorded on the dataset rather than lost in a
            # 500; the details stay in the logs.
            logger.exception("dataset_conversion_failed", format=file_format.value)
            raise IngestionError(_GENERIC_FAILURE) from exc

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
        """Delete the row first, then its objects: rows never point at missing files."""
        dataset = await self.get(workspace, dataset_id)
        keys = [dataset.parquet_storage_key] if dataset.parquet_storage_key else []
        original_key = dataset.original_storage_key
        await self._records.delete(dataset)
        self._audit.record(
            workspace_id=workspace.id,
            actor_id=workspace.user_id,
            action="dataset.deleted",
            resource_type="dataset",
            resource_id=dataset_id,
            details={"name": dataset.name},
        )
        await self._transaction.commit()

        if await self._records.count_sharing_original(workspace.id, original_key) == 0:
            keys.append(original_key)
        await self._delete_objects(keys)
        logger.info("dataset_deleted", dataset_id=str(dataset_id))

    async def _delete_objects(self, keys: Sequence[str]) -> None:
        for key in keys:
            try:
                await self._storage.delete(key)
            except Exception:  # an orphaned object must not fail the request
                logger.warning("storage_delete_failed", key=key, exc_info=True)


def _table_name(base_name: str, table: PreparedTable, table_count: int) -> str:
    if table.sheet_name is None or (table_count == 1 and table.sheet_name.lower() == "sheet1"):
        return base_name
    return f"{base_name} - {table.sheet_name}"[:255]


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


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    """A temp directory created and removed off the event loop (removal can be slow)."""
    path = Path(await anyio.to_thread.run_sync(tempfile.mkdtemp))
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

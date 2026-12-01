"""In-memory stand-ins for storage and repositories, shared by unit tests."""

import io
import uuid
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import BinaryIO

import anyio

from app.db.models import Dataset, DatasetStatus
from app.infra.storage import AsyncReadable


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.fail_on_upload_file = False

    async def upload_stream(self, key: str, source: AsyncReadable, content_type: str) -> None:
        chunks = []
        while chunk := await source.read(64 * 1024):
            chunks.append(chunk)
        self.objects[key] = b"".join(chunks)
        self.content_types[key] = content_type

    async def upload_file(self, key: str, path: Path, content_type: str) -> None:
        if self.fail_on_upload_file:
            raise ConnectionError("storage unavailable")
        self.objects[key] = await anyio.Path(path).read_bytes()
        self.content_types[key] = content_type

    async def download_file(self, key: str, path: Path) -> None:
        await anyio.Path(path).write_bytes(self.objects[key])

    async def stream(self, key: str) -> AsyncIterator[bytes]:
        yield self.objects[key]

    async def delete(self, key: str) -> None:
        self.objects.pop(key, None)


class FakeIncomingFile:
    """Behaves like Starlette's UploadFile for the parts services use."""

    def __init__(self, filename: str, data: bytes, content_type: str | None = None) -> None:
        self._filename = filename
        self._content_type = content_type
        self._buffer = io.BytesIO(data)
        self._size = len(data)

    @property
    def filename(self) -> str | None:
        return self._filename

    @property
    def content_type(self) -> str | None:
        return self._content_type

    @property
    def size(self) -> int | None:
        return self._size

    @property
    def file(self) -> BinaryIO:
        return self._buffer

    async def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)

    async def seek(self, offset: int) -> None:
        self._buffer.seek(offset)


class FakeTransaction:
    def __init__(self) -> None:
        self.commits = 0
        self.rollbacks = 0

    async def commit(self) -> None:
        self.commits += 1

    async def rollback(self) -> None:
        self.rollbacks += 1


class FakeDatasetRecords:
    def __init__(self) -> None:
        self.rows: dict[uuid.UUID, Dataset] = {}

    def add(self, dataset: Dataset) -> None:
        if dataset.id is None:
            dataset.id = uuid.uuid4()
        self.rows[dataset.id] = dataset

    async def get(self, workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> Dataset | None:
        dataset = self.rows.get(dataset_id)
        return dataset if dataset and dataset.workspace_id == workspace_id else None

    async def list(
        self,
        workspace_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
        status: DatasetStatus | None = None,
        ids: Sequence[uuid.UUID] | None = None,
    ) -> Sequence[Dataset]:
        rows = [
            row
            for row in self.rows.values()
            if row.workspace_id == workspace_id
            and (status is None or row.status == status)
            and (ids is None or row.id in ids)
        ]
        return rows[offset : offset + limit]

    async def count(self, workspace_id: uuid.UUID) -> int:
        return sum(1 for row in self.rows.values() if row.workspace_id == workspace_id)

    async def count_sharing_original(self, workspace_id: uuid.UUID, original_key: str) -> int:
        return sum(
            1
            for row in self.rows.values()
            if row.workspace_id == workspace_id and row.original_storage_key == original_key
        )

    async def delete(self, dataset: Dataset) -> None:
        self.rows.pop(dataset.id, None)

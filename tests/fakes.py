"""In-memory stand-ins for storage, repositories, the LLM and the executor."""

import contextlib
import io
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any, BinaryIO

import anyio
from haystack import component
from haystack.dataclasses import ChatMessage, ToolCall

from app.db.models import Dataset, DatasetStatus
from app.executor import ExecutionResult, ExecutionSession, SmallGroupRule
from app.infra.storage import AsyncReadable


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.content_types: dict[str, str] = {}
        self.fail_on_upload_file = False
        self.downloads: list[str] = []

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

    async def upload_bytes(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data
        self.content_types[key] = content_type

    async def download_file(self, key: str, path: Path) -> None:
        self.downloads.append(key)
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

    async def delete_saved_tables_from(
        self, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> Sequence[str]:
        return []


@component
class ScriptedChatGenerator:
    """Replays scripted replies in order; an Exception in the script is raised instead."""

    def __init__(self, replies: Sequence[ChatMessage | Exception]) -> None:
        self._replies = list(replies)
        self.calls: list[list[ChatMessage]] = []
        self.generation_kwargs: list[dict[str, Any] | None] = []
        """Each call's generation settings, in the order of ``calls``."""

    @component.output_types(replies=list[ChatMessage])
    def run(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, list[ChatMessage]]:
        self.calls.append(list(messages))
        self.generation_kwargs.append(generation_kwargs)
        if not self._replies:
            raise AssertionError("the scripted generator ran out of replies")
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"replies": [reply]}

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, list[ChatMessage]]:
        return self.run(messages, generation_kwargs, tools, streaming_callback)


def tool_call(tool: str, model: str = "test-model", **arguments: Any) -> ChatMessage:
    return ChatMessage.from_assistant(
        tool_calls=[ToolCall(tool_name=tool, arguments=arguments, id=uuid.uuid4().hex)],
        meta={"model": model, "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
    )


def answer(text: str, model: str = "test-model") -> ChatMessage:
    return ChatMessage.from_assistant(
        text, meta={"model": model, "usage": {"prompt_tokens": 20, "completion_tokens": 7}}
    )


class FakeExecutor:
    """Returns scripted results and records what it was asked to run."""

    def __init__(self, *results: ExecutionResult) -> None:
        self._results = list(results)
        self.calls: list[tuple[str, dict[str, Path]]] = []
        self.rules: list[SmallGroupRule | None] = []
        self.sessions_opened = 0
        self.sessions_closed = 0

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        self.calls.append((code, dict(datasets)))
        self.rules.append(small_groups)
        return self._results.pop(0) if self._results else ExecutionResult(stdout="")

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[ExecutionSession]:
        """Runs each call through ``execute``; counts the sessions opened and closed."""
        self.sessions_opened += 1
        try:
            yield self
        finally:
            self.sessions_closed += 1


class FakeAudit:
    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []

    def record(
        self,
        *,
        workspace_id: uuid.UUID | None,
        actor_id: uuid.UUID | None,
        action: str,
        resource_type: str,
        resource_id: object = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.events.append(
            {
                "workspace_id": workspace_id,
                "actor_id": actor_id,
                "action": action,
                "resource_type": resource_type,
                "resource_id": resource_id,
                "details": details or {},
            }
        )


class FakeJobs:
    def __init__(self) -> None:
        self.enqueued: list[tuple[str, dict[str, Any], int]] = []

    def enqueue(self, kind: str, payload: dict[str, Any], *, max_attempts: int) -> None:
        self.enqueued.append((kind, payload, max_attempts))


DATASET_PROFILE = {"columns": [{"name": "net_worth", "dtype": "str", "non_numeric_values": [".."]}]}


def make_dataset(
    name: str, key: str | None = "k.parquet", workspace_id: uuid.UUID | None = None
) -> Dataset:
    """A ready dataset (failed when ``key`` is None) with a small profile."""
    return Dataset(
        id=uuid.uuid4(),
        workspace_id=workspace_id or uuid.uuid4(),
        name=name,
        original_filename=f"{name}.csv",
        content_type="text/csv",
        size_bytes=1,
        upload_group_id=uuid.uuid4(),
        original_storage_key="o",
        parquet_storage_key=key,
        row_count=2,
        column_count=1,
        profile=DATASET_PROFILE,
        status=DatasetStatus.READY if key else DatasetStatus.FAILED,
    )

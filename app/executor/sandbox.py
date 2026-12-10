"""The API side of the code sandbox: a CodeExecutor that calls the sandbox service."""

import base64
import binascii
import contextlib
import dataclasses
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import anyio
import httpx
import structlog

from app.executor.artifacts import (
    TABLE_NAME,
    is_acceptable,
    is_parquet,
    is_vegalite,
    table_description,
)
from app.executor.base import (
    ArtifactFile,
    ExecutionResult,
    ExecutionSession,
    SmallGroupRule,
    StatelessSession,
    TableFile,
)

logger = structlog.get_logger(__name__)

_UNAVAILABLE = "The code sandbox is unavailable right now. Try again shortly."
# Time for transfer and start-up on top of the code's own limit. Waiting for a free
# sandbox slot happens before the request, so it is not counted here.
_OVERHEAD_S = 60.0
_CONNECT_ATTEMPTS = 3
_CONNECT_BACKOFF_S = 1.0
_CRLF = b"\r\n"


class _SessionGoneError(Exception):
    """The sandbox no longer has the session (ended as idle, or the sandbox restarted)."""


class SandboxExecutor:
    """Sends executions to the sandbox service.

    A single run (:meth:`execute`) carries its dataset files; the sandbox keeps nothing
    afterwards, so no tenant's data can be left behind for the next one. A session
    (:meth:`session`) leases one sandbox account for an answer: datasets travel once, and
    variables persist between runs until the session ends.

    The sandbox runs `slots` executions at a time. Runs beyond that wait here, before
    their request is sent, so a queue never eats into a run's own time limit.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        token: str,
        *,
        max_artifacts: int,
        max_artifact_bytes: int,
        max_tables: int = 3,
        max_table_bytes: int = 50 * 1024 * 1024,
        slots: int = 1,
        session_wait_s: float = 5.0,
    ) -> None:
        self._http = http
        self._session_wait_s = session_wait_s
        self._slots = anyio.Semaphore(slots)
        self._url = url.rstrip("/")
        self._token = token
        self._max_artifacts = max_artifacts
        self._max_artifact_bytes = max_artifact_bytes
        self._max_tables = max_tables
        self._max_table_bytes = max_table_bytes

    async def ping(self) -> None:
        response = await self._http.get(f"{self._url}/health")
        response.raise_for_status()

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        async with self._slots:
            return await self._run("/v1/execute", code, datasets, timeout_s, small_groups)

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[ExecutionSession]:
        """A sandbox session for the runs of one answer, ended on exit.

        Opened on the first run, so an answer that runs no code leases nothing.
        """
        session = SandboxSession(self)
        try:
            yield session
        finally:
            with anyio.CancelScope(shield=True):
                await session.close()

    async def open_session(self) -> str | None:
        """Lease a sandbox session; None when none is free in time or the sandbox fails."""
        try:
            response = await self._http.post(
                f"{self._url}/v1/sessions",
                json={"wait_s": self._session_wait_s},
                headers=self._auth(),
                timeout=self._session_wait_s + _OVERHEAD_S,
            )
        except httpx.HTTPError:
            logger.warning("sandbox_session_unavailable", reason="request_failed")
            return None
        if response.status_code != 201:
            logger.info("sandbox_session_unavailable", status=response.status_code)
            return None
        return str(response.json()["session_id"])

    async def close_session(self, session_id: str) -> None:
        """End a session (best effort: the sandbox ends idle sessions anyway)."""
        try:
            await self._http.delete(
                f"{self._url}/v1/sessions/{session_id}", headers=self._auth(), timeout=30.0
            )
        except httpx.HTTPError:
            logger.warning("sandbox_session_close_failed")

    async def execute_in_session(
        self,
        session_id: str,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        """Run in a session; raises _SessionGoneError when the sandbox no longer has it."""
        async with self._slots:
            return await self._run(
                f"/v1/sessions/{session_id}/execute", code, datasets, timeout_s, small_groups
            )

    def _auth(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"}

    async def _run(
        self,
        path: str,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None,
    ) -> ExecutionResult:
        fields = {variable: f"dataset-{n}" for n, variable in enumerate(datasets)}
        request = json.dumps(
            {
                "code": code,
                "timeout_s": timeout_s,
                "datasets": fields,
                "small_groups": small_groups.to_request() if small_groups else None,
            }
        )
        files = [(fields[v], Path(p)) for v, p in datasets.items()]
        return await self._send(path, request, files, timeout_s)

    async def _send(
        self, path: str, request: str, files: list[tuple[str, Path]], timeout_s: float
    ) -> ExecutionResult:
        report: dict[str, Any] = {}
        for attempt in range(1, _CONNECT_ATTEMPTS + 1):
            body = await _MultipartStream.build(request, files)  # a stream is single-use
            try:
                response = await self._http.post(
                    f"{self._url}{path}",
                    content=body.chunks(),
                    headers={
                        **self._auth(),
                        "Content-Type": f"multipart/form-data; boundary={body.boundary}",
                        "Content-Length": str(body.length),
                    },
                    timeout=timeout_s + _OVERHEAD_S,
                )
                if response.status_code == 404 and path.startswith("/v1/sessions/"):
                    raise _SessionGoneError
                response.raise_for_status()
                report = response.json()
                break
            except httpx.ConnectError:
                # The request never reached the sandbox (restarting, scaling): safe to retry.
                # Other failures are not retried: the code may already have run.
                if attempt == _CONNECT_ATTEMPTS:
                    logger.exception("sandbox_unreachable", attempts=attempt)
                    return ExecutionResult(stdout="", error=_UNAVAILABLE)
                await anyio.sleep(_CONNECT_BACKOFF_S * attempt)
            except (httpx.HTTPError, ValueError):
                logger.exception("sandbox_request_failed")
                return ExecutionResult(stdout="", error=_UNAVAILABLE)

        return ExecutionResult(
            stdout=str(report.get("stdout", "")),
            error=report.get("error"),
            timed_out=bool(report.get("timed_out")),
            output_truncated=bool(report.get("output_truncated")),
            session_restarted=bool(report.get("session_restarted")),
            artifacts=self._artifacts(report.get("artifacts") or []),
            tables=self._tables(report.get("tables") or []),
            hidden_values=_count(report.get("hidden_values")),
        )

    def _artifacts(self, items: list[dict[str, str]]) -> list[ArtifactFile]:
        """Accept only what the sandbox is supposed to produce; it is not trusted."""
        artifacts = []
        for item in items[: self._max_artifacts]:
            content_type = str(item.get("content_type", ""))
            try:
                data = base64.b64decode(item.get("data_b64", ""), validate=True)
            except (binascii.Error, ValueError, TypeError):
                continue
            if len(data) > self._max_artifact_bytes or not is_acceptable(content_type, data):
                continue
            default = "chart.vl.json" if is_vegalite(content_type) else "chart.png"
            filename = Path(str(item.get("filename", default))).name[:100] or default
            artifacts.append(ArtifactFile(filename, content_type, data))
        return artifacts

    def _tables(self, items: list[dict[str, str]]) -> list[TableFile]:
        """Saved tables, checked for shape only: Bella reads each like an upload."""
        tables = []
        for item in items[: self._max_tables]:
            name = str(item.get("name", ""))
            if not TABLE_NAME.match(name):
                continue
            try:
                data = base64.b64decode(item.get("data_b64", ""), validate=True)
            except (binascii.Error, ValueError, TypeError):
                continue
            if len(data) > self._max_table_bytes or not is_parquet(data):
                continue
            tables.append(TableFile(name, table_description(item.get("description", "")), data))
        return tables


def _count(value: object) -> int:
    """A non-negative count from the sandbox, which is not trusted."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


class SandboxSession:
    """One answer's runs in a sandbox session, opened on the first run.

    Each dataset is uploaded once. If the sandbox lost the session (ended as idle, or
    restarted), a new one is opened, every dataset sent again, and the run reported as
    ``session_restarted``. If no session can be had, the answer carries on with single
    runs (:class:`StatelessSession`), as before sessions existed.
    """

    def __init__(self, executor: SandboxExecutor) -> None:
        self._executor = executor
        self._id: str | None = None
        self._opened_before = False
        self._datasets: dict[str, Path] = {}
        self._sent: set[str] = set()
        self._fallback: StatelessSession | None = None

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        self._datasets.update(datasets)
        if self._fallback is None:
            for _ in range(2):  # at most one reopen: a sandbox that keeps losing it is down
                restarted = self._id is None and self._opened_before
                session_id = self._id or await self._open()
                if session_id is None:
                    break
                new = {v: p for v, p in self._datasets.items() if v not in self._sent}
                try:
                    result = await self._executor.execute_in_session(
                        session_id, code, new, timeout_s, small_groups
                    )
                except _SessionGoneError:
                    logger.info("sandbox_session_lost")
                    self._id = None
                    continue
                self._sent |= set(new)
                if restarted and not result.session_restarted:
                    return dataclasses.replace(result, session_restarted=True)
                return result
            self._fallback = StatelessSession(self._executor)
        return await self._fallback.execute(code, dict(self._datasets), timeout_s, small_groups)

    async def _open(self) -> str | None:
        self._id = await self._executor.open_session()
        self._sent = set()
        if self._id is not None:
            self._opened_before = True
        return self._id

    async def close(self) -> None:
        if self._id is not None:
            session_id, self._id = self._id, None
            await self._executor.close_session(session_id)


class _MultipartStream:
    """A multipart/form-data body streamed from disk, with its exact length known upfront.

    Datasets can be hundreds of megabytes; they are never held in memory whole.
    """

    _CHUNK = 1024 * 1024

    def __init__(self, boundary: str, parts: list[bytes | Path], length: int) -> None:
        self.boundary = boundary
        self.length = length
        self._parts = parts

    @classmethod
    async def build(cls, request_json: str, files: list[tuple[str, Path]]) -> "_MultipartStream":
        boundary = uuid.uuid4().hex
        delimiter = b"--" + boundary.encode() + _CRLF
        first = (
            delimiter
            + b'Content-Disposition: form-data; name="request"'
            + _CRLF
            + _CRLF
            + request_json.encode()
            + _CRLF
        )
        parts: list[bytes | Path] = [first]
        length = len(first)
        for field, path in files:
            disposition = f'form-data; name="{field}"; filename="{field}.parquet"'
            header = (
                delimiter
                + b"Content-Disposition: "
                + disposition.encode()
                + _CRLF
                + b"Content-Type: application/vnd.apache.parquet"
                + _CRLF
                + _CRLF
            )
            size = (await anyio.Path(path).stat()).st_size
            parts += [header, path, _CRLF]
            length += len(header) + size + len(_CRLF)
        closing = b"--" + boundary.encode() + b"--" + _CRLF
        parts.append(closing)
        return cls(boundary, parts, length + len(closing))

    async def chunks(self) -> AsyncIterator[bytes]:
        for part in self._parts:
            if isinstance(part, bytes):
                yield part
                continue
            async with await anyio.open_file(part, "rb") as handle:
                while chunk := await handle.read(self._CHUNK):
                    yield chunk

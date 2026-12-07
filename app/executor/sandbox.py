"""The API side of the code sandbox: a CodeExecutor that calls the sandbox service."""

import base64
import binascii
import json
import uuid
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

import anyio
import httpx
import structlog

from app.executor.artifacts import is_acceptable, is_vegalite
from app.executor.base import ArtifactFile, ExecutionResult

logger = structlog.get_logger(__name__)

_UNAVAILABLE = "The code sandbox is unavailable right now. Try again shortly."
# Time for transfer and start-up on top of the code's own limit. Waiting for a free
# sandbox slot happens before the request, so it is not counted here.
_OVERHEAD_S = 60.0
_CONNECT_ATTEMPTS = 3
_CONNECT_BACKOFF_S = 1.0
_CRLF = b"\r\n"


class SandboxExecutor:
    """Sends each execution to the sandbox service.

    Dataset files travel with every request; the sandbox keeps nothing between runs, so
    no tenant's data can be left behind for the next one.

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
        slots: int = 1,
    ) -> None:
        self._http = http
        self._slots = anyio.Semaphore(slots)
        self._url = url.rstrip("/")
        self._token = token
        self._max_artifacts = max_artifacts
        self._max_artifact_bytes = max_artifact_bytes

    async def ping(self) -> None:
        response = await self._http.get(f"{self._url}/health")
        response.raise_for_status()

    async def execute(
        self, code: str, datasets: Mapping[str, Path], timeout_s: float
    ) -> ExecutionResult:
        fields = {variable: f"dataset-{n}" for n, variable in enumerate(datasets)}
        request = json.dumps({"code": code, "timeout_s": timeout_s, "datasets": fields})
        files = [(fields[v], Path(p)) for v, p in datasets.items()]
        async with self._slots:
            return await self._send(request, files, timeout_s)

    async def _send(
        self, request: str, files: list[tuple[str, Path]], timeout_s: float
    ) -> ExecutionResult:
        for attempt in range(1, _CONNECT_ATTEMPTS + 1):
            body = await _MultipartStream.build(request, files)  # a stream is single-use
            try:
                response = await self._http.post(
                    f"{self._url}/v1/execute",
                    content=body.chunks(),
                    headers={
                        "Authorization": f"Bearer {self._token}",
                        "Content-Type": f"multipart/form-data; boundary={body.boundary}",
                        "Content-Length": str(body.length),
                    },
                    timeout=timeout_s + _OVERHEAD_S,
                )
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
            artifacts=self._artifacts(report.get("artifacts") or []),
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

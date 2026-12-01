"""The API side of the code sandbox: a CodeExecutor that calls the sandbox service."""

import base64
import binascii
import json
from collections.abc import Mapping
from pathlib import Path

import anyio
import httpx
import structlog

from app.executor.base import ArtifactFile, ExecutionResult

logger = structlog.get_logger(__name__)

_UNAVAILABLE = "The code sandbox is unavailable right now. Try again shortly."
_ALLOWED_ARTIFACT_TYPES = frozenset({"image/png"})
# Time for transfer and queueing on top of the code's own limit.
_OVERHEAD_S = 60.0


class SandboxExecutor:
    """Sends each execution to the sandbox service.

    Dataset files travel with every request; the sandbox keeps nothing between runs, so
    no tenant's data can be left behind for the next one.
    """

    def __init__(
        self,
        http: httpx.AsyncClient,
        url: str,
        token: str,
        *,
        max_artifacts: int,
        max_artifact_bytes: int,
    ) -> None:
        self._http = http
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
        files = []
        fields = {}
        for index, (variable, path) in enumerate(datasets.items()):
            field = f"dataset-{index}"
            fields[variable] = field
            # Read off the event loop. Phase 3 can stream large files instead.
            data = await anyio.Path(path).read_bytes()
            files.append((field, (f"{field}.parquet", data, "application/vnd.apache.parquet")))
        request = json.dumps({"code": code, "timeout_s": timeout_s, "datasets": fields})

        try:
            response = await self._http.post(
                f"{self._url}/v1/execute",
                data={"request": request},
                files=files or None,
                headers={"Authorization": f"Bearer {self._token}"},
                timeout=timeout_s + _OVERHEAD_S,
            )
            response.raise_for_status()
            report = response.json()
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
            content_type = item.get("content_type", "")
            try:
                data = base64.b64decode(item.get("data_b64", ""), validate=True)
            except (binascii.Error, ValueError):
                continue
            if content_type not in _ALLOWED_ARTIFACT_TYPES or len(data) > self._max_artifact_bytes:
                continue
            if not data.startswith(b"\x89PNG"):
                continue
            filename = Path(item.get("filename", "chart.png")).name[:100] or "chart.png"
            artifacts.append(ArtifactFile(filename, content_type, data))
        return artifacts

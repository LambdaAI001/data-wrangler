"""The sandbox's HTTP server. Run with: uvicorn app.sandbox.server:create_app --factory

Deployed in its own hardened container (see docker-compose.yml): no route to the internet
or to Bella's databases, read-only filesystem, all Linux capabilities dropped except those
needed to run code as a separate unprivileged account. Executions run one at a time, so
one tenant's code never runs alongside another's; scale by adding containers.

Protocol (``POST /v1/execute``, bearer token): a multipart form with a ``request`` field,
JSON ``{"code", "timeout_s", "datasets": {variable: file field name}}``, plus one file
field per dataset (Parquet). The response is the ExecutionResult as JSON, artifacts
base64-encoded.
"""

import base64
import contextlib
import functools
import hmac
import json
import os
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import anyio
import structlog
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.applications import Starlette
from starlette.datastructures import UploadFile
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from app.core.logging import configure_logging
from app.executor.accounts import RunAs
from app.executor.base import ExecutionResult
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor

logger = structlog.get_logger(__name__)


class SandboxSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BELLA_SANDBOX_", extra="ignore")

    token: SecretStr
    run_as_user: str | None = None
    """Base name of the accounts code runs as: slot N uses ``<name>-N``. Required in
    containers; unset only for local tests."""
    slots: int = Field(default=1, ge=1)
    """Runs executed at once, each in its own account. Workers must use the same value."""
    max_timeout_s: float = Field(default=120.0, gt=0)
    memory_mb: int = Field(default=2048, ge=256)
    max_output_chars: int = Field(default=20_000, ge=1_000)
    max_artifacts: int = Field(default=5, ge=0)
    max_artifact_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    max_chart_rows: int = Field(default=5_000, ge=1)
    """Rows of data an interactive (Vega-Lite) chart may embed."""
    max_request_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    log_level: str = "INFO"
    log_json: bool = True


def resolve_account(name: str) -> RunAs:
    if sys.platform == "win32":
        raise RuntimeError("The sandbox's run_as_user is only supported on POSIX systems.")
    import pwd

    entry = pwd.getpwnam(name)
    if entry.pw_uid == 0:
        raise RuntimeError("The sandbox must not run code as root.")
    return RunAs(uid=entry.pw_uid, gid=entry.pw_gid)


def create_app(settings: SandboxSettings | None = None) -> Starlette:
    settings = settings or SandboxSettings()  # the token comes from the environment
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    if settings.run_as_user is None:
        logger.warning("sandbox_without_account_separation", hint="set BELLA_SANDBOX_RUN_AS_USER")
    limits = ExecutorLimits(
        memory_bytes=settings.memory_mb * 1024 * 1024,
        max_output_chars=settings.max_output_chars,
        max_artifacts=settings.max_artifacts,
        max_artifact_bytes=settings.max_artifact_bytes,
        max_chart_rows=settings.max_chart_rows,
    )
    executors = [
        SubprocessExecutor(
            limits,
            run_as=(
                resolve_account(f"{settings.run_as_user}-{slot}") if settings.run_as_user else None
            ),
        )
        for slot in range(1, settings.slots + 1)
    ]
    for executor in executors:
        executor.purge()  # a crash may have left a previous run's files or processes behind
    _clear_scratch()
    free = list(executors)
    slots = anyio.Semaphore(len(executors))
    expected = f"Bearer {settings.token.get_secret_value()}".encode()

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def execute(request: Request) -> JSONResponse:
        given = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return _error(401, "unauthenticated")
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit() or int(declared) > settings.max_request_bytes:
            return _error(413, "request_too_large")

        form = await request.form(max_files=100, max_fields=10)
        try:
            payload = json.loads(str(form["request"]))
            code = str(payload["code"])
            timeout_s = min(float(payload["timeout_s"]), settings.max_timeout_s)
            fields = dict(payload.get("datasets", {}))
        except (KeyError, ValueError, TypeError, ValidationError):
            return _error(400, "bad_request")

        async with slots:
            executor = free.pop()
            make_staging = functools.partial(tempfile.mkdtemp, prefix="bella-in-")
            staging = Path(await anyio.to_thread.run_sync(make_staging))
            try:
                datasets: dict[str, Path] = {}
                for variable, field in fields.items():
                    upload = form.get(field)
                    if not isinstance(upload, UploadFile) or not str(variable).isidentifier():
                        return _error(400, "bad_request")
                    path = staging / f"{len(datasets)}.parquet"
                    async with await anyio.open_file(path, "wb") as out:
                        while chunk := await upload.read(1024 * 1024):
                            await out.write(chunk)
                    datasets[str(variable)] = path
                # The code's account must be able to read the inputs; no other slot's can.
                await anyio.to_thread.run_sync(_share_with, staging, executor.run_as)
                result = await executor.execute(code, datasets, timeout_s)
            finally:
                free.append(executor)
                await anyio.to_thread.run_sync(
                    functools.partial(shutil.rmtree, staging, ignore_errors=True)
                )
        logger.info(
            "sandbox_executed",
            ok=result.ok,
            timed_out=result.timed_out,
            datasets=len(fields),
            artifacts=len(result.artifacts),
        )
        return JSONResponse(_serialise(result))

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        for executor in executors:  # the first runs start warm too
            await anyio.to_thread.run_sync(executor.prepare)
        try:
            yield
        finally:
            for executor in executors:
                await anyio.to_thread.run_sync(executor.close)

    return Starlette(
        routes=[Route("/health", health), Route("/v1/execute", execute, methods=["POST"])],
        lifespan=lifespan,
    )


def _clear_scratch() -> None:
    """Remove what a crashed server left in its scratch space (the accounts' own files are
    already purged), before any run starts."""
    for stale in Path(tempfile.gettempdir()).glob("bella-*"):
        _reclaim(stale)
        shutil.rmtree(stale, ignore_errors=True)


def _reclaim(path: Path) -> None:
    """Take back ownership (CHOWN is the server's only file capability) so it can delete."""
    if sys.platform == "win32":
        return
    with contextlib.suppress(OSError):
        os.chown(path, 0, 0, follow_symlinks=False)
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o700)
            for child in path.iterdir():
                _reclaim(child)


def _share_with(directory: Path, run_as: RunAs | None) -> None:
    """Let the slot's account (through its private group) read ``directory``."""
    if sys.platform == "win32" or run_as is None:
        directory.chmod(0o755)  # local tests: one account
        return
    os.chown(directory, -1, run_as.gid)
    directory.chmod(0o750)


def _serialise(result: ExecutionResult) -> dict[str, Any]:
    return {
        "stdout": result.stdout,
        "error": result.error,
        "timed_out": result.timed_out,
        "output_truncated": result.output_truncated,
        "artifacts": [
            {
                "filename": a.filename,
                "content_type": a.content_type,
                "data_b64": base64.b64encode(a.data).decode("ascii"),
            }
            for a in result.artifacts
        ],
    }


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status)

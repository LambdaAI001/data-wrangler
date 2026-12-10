"""The sandbox's HTTP server. Run with: uvicorn app.sandbox.server:create_app --factory

Deployed in its own hardened container (see docker-compose.yml): no route to the internet
or to Bella's databases, read-only filesystem, all Linux capabilities dropped except those
needed to run code as separate unprivileged accounts.

Accounts, runs and sessions
---------------------------
Code runs as one of ``accounts`` OS accounts (``<run_as_user>-1`` ...), and an account
serves one tenant at a time: it is purged (every process killed, every file deleted)
before anyone else's code runs as it.

- ``POST /v1/execute``: one run in a fresh process, on a free account.
- ``POST /v1/sessions``: lease an account for one answer. ``POST /v1/sessions/{id}/execute``
  runs code in the session's process, where variables persist between runs; datasets are
  uploaded once, with the first run that needs them. ``DELETE /v1/sessions/{id}`` ends it.
  Sessions idle longer than ``session_idle_s`` (a worker that died, say) are ended too.

At most ``slots`` runs execute at once (CPU), and at most ``sessions`` sessions are open
(memory). There are ``slots + sessions`` accounts, so a single run always finds a free one;
when every session is taken, ``POST /v1/sessions`` answers 503 after a short wait and the
caller runs without a session.

Run requests are multipart forms: a ``request`` field, JSON ``{"code", "timeout_s",
"datasets": {variable: file field name}}``, plus one file field per dataset (Parquet).
Responses are the ExecutionResult as JSON, artifacts and saved tables base64-encoded.
Every request needs the bearer token.
"""

import base64
import contextlib
import functools
import hmac
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
import structlog
from pydantic import Field, SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from starlette.applications import Starlette
from starlette.datastructures import FormData, UploadFile
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from app.core.logging import configure_logging
from app.executor.accounts import RunAs
from app.executor.base import ExecutionResult, SmallGroupRule
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor, SubprocessSession

logger = structlog.get_logger(__name__)


class SandboxSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BELLA_SANDBOX_", extra="ignore")

    token: SecretStr
    run_as_user: str | None = None
    """Base name of the accounts code runs as: account N is ``<name>-N``. Required in
    containers; unset only for local tests."""
    slots: int = Field(default=1, ge=1)
    """Runs executed at once. Workers must use the same value."""
    sessions: int = Field(default=1, ge=0)
    """Sessions open at once (each holds an account and its data in memory); 0 disables
    them. The image must have ``slots + sessions`` accounts."""
    session_idle_s: float = Field(default=300.0, gt=0)
    """A session unused this long is ended (its worker may have died)."""
    session_max_age_s: float = Field(default=3600.0, gt=0)
    session_max_wait_s: float = Field(default=30.0, ge=0)
    """The longest a caller may wait for a free session."""
    max_timeout_s: float = Field(default=120.0, gt=0)
    memory_mb: int = Field(default=2048, ge=256)
    max_output_chars: int = Field(default=20_000, ge=1_000)
    max_artifacts: int = Field(default=5, ge=0)
    max_artifact_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    max_chart_rows: int = Field(default=5_000, ge=1)
    """Rows of data an interactive (Vega-Lite) chart may embed."""
    max_tables: int = Field(default=3, ge=0)
    """Tables one run may save (save_table). Workers must use the same value."""
    max_table_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    max_request_bytes: int = Field(default=2 * 1024 * 1024 * 1024, gt=0)
    log_level: str = "INFO"
    log_json: bool = True

    @property
    def accounts(self) -> int:
        return self.slots + self.sessions


def resolve_account(name: str) -> RunAs:
    if sys.platform == "win32":
        raise RuntimeError("The sandbox's run_as_user is only supported on POSIX systems.")
    import pwd

    try:
        entry = pwd.getpwnam(name)
    except KeyError:
        raise RuntimeError(
            f"No account {name!r}: the image needs one per slot and per session "
            "(BELLA_SANDBOX_SLOTS + BELLA_SANDBOX_SESSIONS)."
        ) from None
    if entry.pw_uid == 0:
        raise RuntimeError("The sandbox must not run code as root.")
    return RunAs(uid=entry.pw_uid, gid=entry.pw_gid)


@dataclass(slots=True)
class _Session:
    executor: SubprocessExecutor
    session: SubprocessSession
    staging: Path
    """The session's datasets, readable by its account only."""
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    created: float = field(default_factory=time.monotonic)
    last_used: float = field(default_factory=time.monotonic)
    uploads: int = 0


@dataclass(frozen=True, slots=True)
class _Run:
    code: str
    timeout_s: float
    fields: dict[str, str]
    form: FormData
    small_groups: SmallGroupRule | None = None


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
        max_tables=settings.max_tables,
        max_table_bytes=settings.max_table_bytes,
    )
    executors = [
        SubprocessExecutor(
            limits,
            run_as=(
                resolve_account(f"{settings.run_as_user}-{number}")
                if settings.run_as_user
                else None
            ),
        )
        for number in range(1, settings.accounts + 1)
    ]
    for executor in executors:
        executor.purge()  # a crash may have left a previous run's files or processes behind
    _clear_scratch()
    free = list(executors)
    runs = anyio.Semaphore(settings.slots)
    leases = anyio.Semaphore(settings.sessions) if settings.sessions else None
    sessions: dict[str, _Session] = {}
    expected = f"Bearer {settings.token.get_secret_value()}".encode()

    def authorised(request: Request) -> bool:
        given = request.headers.get("authorization", "").encode()
        return hmac.compare_digest(given, expected)

    async def read_run(request: Request) -> _Run | JSONResponse:
        declared = request.headers.get("content-length")
        if declared is None or not declared.isdigit() or int(declared) > settings.max_request_bytes:
            return _error(413, "request_too_large")
        form = await request.form(max_files=100, max_fields=10)
        try:
            payload = json.loads(str(form["request"]))
            code = str(payload["code"])
            timeout_s = min(float(payload["timeout_s"]), settings.max_timeout_s)
            fields = {str(k): str(v) for k, v in dict(payload.get("datasets", {})).items()}
            small_groups = SmallGroupRule.from_request(payload.get("small_groups"))
        except (KeyError, ValueError, TypeError, ValidationError):
            return _error(400, "bad_request")
        if not all(variable.isidentifier() for variable in fields):
            return _error(400, "bad_request")
        return _Run(code, timeout_s, fields, form, small_groups)

    async def save_uploads(run: _Run, directory: Path, first: int) -> dict[str, Path] | None:
        """Write the run's dataset files into ``directory``; None if one is missing."""
        datasets: dict[str, Path] = {}
        for number, (variable, field_name) in enumerate(run.fields.items(), start=first):
            upload = run.form.get(field_name)
            if not isinstance(upload, UploadFile):
                return None
            path = directory / f"{number}.parquet"
            async with await anyio.open_file(path, "wb") as out:
                while chunk := await upload.read(1024 * 1024):
                    await out.write(chunk)
            datasets[variable] = path
        return datasets

    async def health(_: Request) -> JSONResponse:
        return JSONResponse({"status": "ok"})

    async def execute(request: Request) -> Response:
        if not authorised(request):
            return _error(401, "unauthenticated")
        run = await read_run(request)
        if isinstance(run, JSONResponse):
            return run
        async with runs:
            # Never empty: sessions hold at most `sessions` accounts, runs at most `slots`.
            executor = free.pop()
            staging = await _make_staging()
            try:
                datasets = await save_uploads(run, staging, 0)
                if datasets is None:
                    return _error(400, "bad_request")
                # The code's account must be able to read the inputs; no other account can.
                await anyio.to_thread.run_sync(_share_with, staging, executor.run_as)
                result = await executor.execute(run.code, datasets, run.timeout_s, run.small_groups)
            finally:
                free.append(executor)
                await _remove(staging)
        logger.info(
            "sandbox_executed",
            ok=result.ok,
            timed_out=result.timed_out,
            datasets=len(run.fields),
            artifacts=len(result.artifacts),
        )
        return JSONResponse(_serialise(result))

    async def open_session(request: Request) -> Response:
        if not authorised(request):
            return _error(401, "unauthenticated")
        try:
            body = await request.json() if await request.body() else {}
            wait_s = min(max(float(body.get("wait_s", 0)), 0.0), settings.session_max_wait_s)
        except (ValueError, TypeError, AttributeError):
            return _error(400, "bad_request")
        if leases is None:
            return _error(503, "no_session_available")
        if not await _acquire_within(leases, wait_s):
            return _error(503, "no_session_available")
        executor = free.pop()  # never empty while a lease is held
        try:
            staging = await _make_staging()
            await anyio.to_thread.run_sync(_share_with, staging, executor.run_as)
        except BaseException:
            free.append(executor)
            leases.release()
            raise
        session_id = secrets.token_urlsafe(24)
        sessions[session_id] = _Session(executor, SubprocessSession(executor), staging)
        logger.info("sandbox_session_opened", open=len(sessions))
        return JSONResponse(
            {"session_id": session_id, "idle_timeout_s": settings.session_idle_s},
            status_code=201,
        )

    async def close_session(session_id: str, reason: str) -> None:
        entry = sessions.pop(session_id, None)
        if entry is None:
            return
        with anyio.CancelScope(shield=True):
            async with entry.lock:  # let a running execution finish first
                await anyio.to_thread.run_sync(entry.session.close)
            await _remove(entry.staging)
            free.append(entry.executor)
            if leases is not None:
                leases.release()
        logger.info("sandbox_session_closed", reason=reason, open=len(sessions))

    async def execute_in_session(request: Request) -> Response:
        if not authorised(request):
            return _error(401, "unauthenticated")
        session_id = request.path_params["session_id"]
        entry = sessions.get(session_id)
        if entry is None:
            return _error(404, "session_not_found")
        run = await read_run(request)
        if isinstance(run, JSONResponse):
            return run
        async with entry.lock:
            if sessions.get(session_id) is not entry:
                return _error(404, "session_not_found")  # ended while this request waited
            entry.last_used = time.monotonic()
            datasets = await save_uploads(run, entry.staging, entry.uploads)
            if datasets is None:
                return _error(400, "bad_request")
            entry.uploads += len(datasets)
            await anyio.to_thread.run_sync(_share_with, entry.staging, entry.executor.run_as)
            async with runs:
                result = await entry.session.execute(
                    run.code, datasets, run.timeout_s, run.small_groups
                )
            entry.last_used = time.monotonic()
        logger.info(
            "sandbox_session_executed",
            ok=result.ok,
            timed_out=result.timed_out,
            restarted=result.session_restarted,
            datasets=len(datasets),
            artifacts=len(result.artifacts),
        )
        return JSONResponse(_serialise(result))

    async def delete_session(request: Request) -> Response:
        if not authorised(request):
            return _error(401, "unauthenticated")
        session_id = request.path_params["session_id"]
        if session_id not in sessions:
            return _error(404, "session_not_found")
        await close_session(session_id, "closed")
        return Response(status_code=204)

    async def reap(every_s: float) -> None:
        while True:
            await anyio.sleep(every_s)
            now = time.monotonic()
            for session_id, entry in list(sessions.items()):
                if entry.lock.locked():
                    continue  # running code: its own timeout applies
                if now - entry.last_used > settings.session_idle_s:
                    await close_session(session_id, "idle")
                elif now - entry.created > settings.session_max_age_s:
                    await close_session(session_id, "max_age")

    @contextlib.asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        for executor in executors:  # the first runs start warm too
            await anyio.to_thread.run_sync(executor.prepare)
        try:
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(reap, min(settings.session_idle_s / 4, 15.0))
                try:
                    yield
                finally:
                    tasks.cancel_scope.cancel()
        finally:
            for session_id in list(sessions):
                await close_session(session_id, "shutdown")
            for executor in executors:
                await anyio.to_thread.run_sync(executor.close)

    return Starlette(
        routes=[
            Route("/health", health),
            Route("/v1/execute", execute, methods=["POST"]),
            Route("/v1/sessions", open_session, methods=["POST"]),
            Route("/v1/sessions/{session_id}/execute", execute_in_session, methods=["POST"]),
            Route("/v1/sessions/{session_id}", delete_session, methods=["DELETE"]),
        ],
        lifespan=lifespan,
    )


async def _acquire_within(semaphore: anyio.Semaphore, wait_s: float) -> bool:
    """Acquire ``semaphore`` if it frees up within ``wait_s``; a free one is taken at once
    (a zero wait still succeeds, which a cancel scope alone would not allow)."""
    try:
        semaphore.acquire_nowait()
    except anyio.WouldBlock:
        pass
    else:
        return True
    with anyio.move_on_after(wait_s):
        await semaphore.acquire()
        return True  # no await after acquiring: a lease is never lost to the timeout
    return False


async def _make_staging() -> Path:
    make = functools.partial(tempfile.mkdtemp, prefix="bella-in-")
    return Path(await anyio.to_thread.run_sync(make))


async def _remove(directory: Path) -> None:
    await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, directory, ignore_errors=True))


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
    """Let the account (through its private group) read ``directory`` and its files."""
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
        "session_restarted": result.session_restarted,
        "hidden_values": result.hidden_values,
        "artifacts": [
            {
                "filename": a.filename,
                "content_type": a.content_type,
                "data_b64": base64.b64encode(a.data).decode("ascii"),
            }
            for a in result.artifacts
        ],
        "tables": [
            {
                "name": t.name,
                "description": t.description,
                "data_b64": base64.b64encode(t.data).decode("ascii"),
            }
            for t in result.tables
        ],
    }


def _error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code}}, status_code=status)

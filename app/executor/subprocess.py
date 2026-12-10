"""Run code in a separate Python process: one per run, or one per session.

THIS IS NOT A SECURITY BOUNDARY. The child runs as the same OS user as the API, can read
any file that user can read (including other processes' environments under /proc), and
has network access. What it does provide is isolation from *accidents*: the API process
never runs the code, a hard timeout kills runaway loops, rlimits cap memory and CPU on
POSIX systems, output is capped, and the child gets an environment with no secrets.
Phase 2 replaces this with a container sandbox behind the same CodeExecutor interface.
"""

import contextlib
import dataclasses
import functools
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any, Literal

import anyio
import structlog

from app.core.config import Settings
from app.executor.accounts import PURGE_SCRIPT, RunAs, hand_over
from app.executor.artifacts import (
    TABLE_NAME,
    is_acceptable,
    is_parquet,
    table_description,
    table_filename,
)
from app.executor.base import (
    ArtifactFile,
    ExecutionResult,
    ExecutionSession,
    SmallGroupRule,
    TableFile,
)
from app.executor.font_cache import FontCache

logger = structlog.get_logger(__name__)

_RUNNER = Path(__file__).with_name("runner.py")
# Variables the child needs to start; everything else (notably BELLA_* secrets) is withheld.
_PASSTHROUGH_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL", "TZ")


@dataclass(frozen=True, slots=True)
class ExecutorLimits:
    memory_bytes: int
    max_output_chars: int
    max_artifacts: int
    max_artifact_bytes: int
    eager_load_max_bytes: int = 200 * 1024 * 1024
    """Parquet files up to this size are preloaded as DataFrames; larger ones are SQL-only."""
    max_chart_rows: int = 5_000
    """Rows of data an interactive (Vega-Lite) chart may embed; the code must aggregate."""
    session_cpu_seconds: int = 1_800
    """CPU time a session process may use over all its runs (each run is limited too)."""
    max_tables: int = 3
    """Tables one run may save with ``save_table``."""
    max_table_bytes: int = 50 * 1024 * 1024
    """The largest saved table, as Parquet."""

    @classmethod
    def from_settings(cls, settings: Settings) -> "ExecutorLimits":
        return cls(
            memory_bytes=settings.executor_memory_mb * 1024 * 1024,
            max_output_chars=settings.executor_max_output_chars,
            max_artifacts=settings.executor_max_artifacts,
            max_artifact_bytes=settings.executor_max_artifact_bytes,
            eager_load_max_bytes=settings.executor_eager_load_max_bytes,
            max_tables=settings.executor_max_tables,
            max_table_bytes=settings.executor_max_table_bytes,
        )


# Protocol channel limits (see _read_lines).
_MAX_LINE = 4096
_MAX_QUEUED = 1000


@dataclass(slots=True)
class _Runner:
    """A started runner process waiting for its first message, with its own directory."""

    workdir: Path
    process: "subprocess.Popen[bytes]"
    log: IO[bytes]
    lines: "queue.Queue[str | None]" = field(
        default_factory=lambda: queue.Queue(maxsize=_MAX_QUEUED)
    )
    """Session mode: lines from the protocol channel (None at end of stream)."""


class SubprocessExecutor:
    """Runs each execution in a fresh ``python -I`` process in its own temp directory.

    With ``run_as`` (inside the sandbox container, whose server runs as a capability-
    restricted root) the code runs as that account instead, cannot read the server's
    files or environment, and is purged after every run.

    One spare process is kept ready: it is started after the previous run's purge (so
    nothing of that run can reach it), imports the libraries while idle, and serves the
    next request. A process serves one run, or the runs of one session (:meth:`session`):
    never two tenants' work.
    """

    def __init__(
        self, limits: ExecutorLimits, python: str = sys.executable, run_as: RunAs | None = None
    ) -> None:
        self._limits = limits
        self._python = python
        self._run_as = run_as
        self._spare: _Runner | None = None
        self._spare_lock = threading.Lock()
        self._fonts = FontCache(python)

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        # subprocess.run in a worker thread (rather than asyncio subprocesses) works on every
        # event loop, including the selector loop uvicorn uses on Windows with --reload.
        return await anyio.to_thread.run_sync(
            functools.partial(self._execute_blocking, code, dict(datasets), timeout_s, small_groups)
        )

    def _execute_blocking(
        self,
        code: str,
        datasets: dict[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None,
    ) -> ExecutionResult:
        runner = self._take_spare() or self._start_runner()
        try:
            return self._run(runner, code, datasets, timeout_s, small_groups)
        finally:
            _stop(runner)
            self.purge()
            shutil.rmtree(runner.workdir, ignore_errors=True)
            self.prepare()

    @contextlib.asynccontextmanager
    async def session(self) -> AsyncIterator[ExecutionSession]:
        """A Python session for the runs of one answer: variables persist between them.

        The process starts on the first run and is stopped, its account purged, on exit.
        """
        session = SubprocessSession(self)
        try:
            yield session
        finally:
            await anyio.to_thread.run_sync(session.close)

    def prepare(self) -> None:
        """Start the spare process for the next run, if there is none."""
        with self._spare_lock:
            if self._spare is None:
                self._spare = self._start_runner()

    def close(self) -> None:
        """Stop the spare process and remove its directory."""
        with self._spare_lock:
            spare, self._spare = self._spare, None
        if spare is not None:
            _stop(spare)
            self.purge()  # the server cannot delete the account's files itself
            shutil.rmtree(spare.workdir, ignore_errors=True)
        self._fonts.remove()

    def _take_spare(self) -> _Runner | None:
        with self._spare_lock:
            spare, self._spare = self._spare, None
        if spare is not None and spare.process.poll() is not None:
            # It died while waiting (a concurrent run's purge, say): start a fresh one.
            _stop(spare)
            shutil.rmtree(spare.workdir, ignore_errors=True)
            return None
        return spare

    def _start_runner(self) -> _Runner:
        workdir = Path(tempfile.mkdtemp(prefix="bella-exec-"))
        (workdir / "artifacts").mkdir()
        fonts = self._fonts.copy_into(workdir / ".matplotlib")
        log = (workdir / "process.log").open("wb")
        if self._run_as is not None:
            # Hand the directory over only after the server's own files exist.
            hand_over([*fonts, workdir / "artifacts", workdir], self._run_as)
        # stdout is a pipe: a session reports on it (a single run's stray output on file
        # descriptor 1 is read and dropped). Everything else the process writes is logged.
        process = subprocess.Popen(  # noqa: S603  (fixed argv, no shell)
            [self._python, "-I", str(_RUNNER)],
            cwd=workdir,
            env=self._child_env(workdir),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log,
            **self._identity(),
        )
        return _Runner(workdir, process, log)

    def _run(
        self,
        runner: _Runner,
        code: str,
        datasets: dict[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None,
    ) -> ExecutionResult:
        artifacts_dir = runner.workdir / "artifacts"
        result_path = runner.workdir / "result.json"
        request = {
            **self._runner_settings(),
            "code": code,
            "datasets": _paths(datasets),
            "small_groups": small_groups.to_request() if small_groups else None,
            "artifacts_dir": str(artifacts_dir),
            "result_path": str(result_path),
            "cpu_seconds": _cpu_seconds(timeout_s),
        }
        try:
            # The time limit runs from the hand-off: a spare's imports are already done.
            runner.process.communicate(json.dumps(request).encode(), timeout=timeout_s)
        except subprocess.TimeoutExpired:
            return ExecutionResult(
                stdout="", error=f"Execution timed out after {timeout_s:g} seconds.", timed_out=True
            )

        if not result_path.exists():
            # Killed (e.g. by the memory limit) or exited before reporting.
            return _crashed(runner)
        return self._read_result(result_path, artifacts_dir)

    def _read_result(self, result_path: Path, artifacts_dir: Path) -> ExecutionResult:
        report = json.loads(result_path.read_text(encoding="utf-8"))
        return ExecutionResult(
            stdout=report["stdout"],
            error=report["error"],
            artifacts=self._collect_artifacts(artifacts_dir, report["artifacts"]),
            tables=self._collect_tables(artifacts_dir, report.get("tables") or []),
            output_truncated=report["output_truncated"],
            hidden_values=_count(report.get("hidden_values")),
        )

    def _runner_settings(self) -> dict[str, Any]:
        """The limits every runner process applies (a run's or a session's)."""
        return {
            "memory_bytes": self._limits.memory_bytes,
            "max_output_chars": self._limits.max_output_chars,
            "max_artifacts": self._limits.max_artifacts,
            "max_artifact_bytes": self._limits.max_artifact_bytes,
            "max_chart_rows": self._limits.max_chart_rows,
            "eager_load_max_bytes": self._limits.eager_load_max_bytes,
            "max_tables": self._limits.max_tables,
            "max_table_bytes": self._limits.max_table_bytes,
        }

    @property
    def run_as(self) -> RunAs | None:
        return self._run_as

    def _identity(self) -> dict[str, Any]:
        if self._run_as is None:
            return {}
        # umask 027: what the code writes is never readable by other slots' accounts.
        return {
            "user": self._run_as.uid,
            "group": self._run_as.gid,
            "extra_groups": [],
            "umask": 0o027,
        }

    def purge(self) -> None:
        """Kill every process and delete every file of the code's account (no-op without
        ``run_as``). Runs after each execution, and at sandbox startup."""
        if self._run_as is None:
            return
        # Every world-writable place the account could have left files, plus our scratch.
        shared = ("/tmp", "/var/tmp", "/dev/shm")  # noqa: S108  (purged, not used)
        roots = sorted({*shared, tempfile.gettempdir()})
        try:
            subprocess.run(  # noqa: S603
                [self._python, "-I", "-c", PURGE_SCRIPT, *roots],
                env={"PATH": os.environ.get("PATH", "")},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
                **self._identity(),
            )
        except subprocess.TimeoutExpired:
            logger.error("executor_purge_timed_out")
        # The account can empty its run directories but not remove them from the shared
        # temp directory; the server removes what is left (crashes, the spare).
        # Only this account's: other slots may be running in theirs.
        for leftover in Path(tempfile.gettempdir()).glob("bella-exec-*"):
            with contextlib.suppress(OSError):
                if leftover.stat().st_uid == self._run_as.uid:
                    shutil.rmtree(leftover, ignore_errors=True)

    def _collect_artifacts(
        self, directory: Path, items: list[dict[str, str]]
    ) -> list[ArtifactFile]:
        artifacts = []
        for item in items[: self._limits.max_artifacts]:
            name = Path(str(item.get("filename", ""))).name
            content_type = str(item.get("content_type", ""))
            path = directory / name
            if (
                not name
                or not path.is_file()
                or path.stat().st_size > self._limits.max_artifact_bytes
            ):
                logger.warning("executor_artifact_skipped", filename=name)
                continue
            # The code could have rewritten the file after the runner checked it.
            data = path.read_bytes()
            if not is_acceptable(content_type, data):
                logger.warning("executor_artifact_rejected", filename=name)
                continue
            artifacts.append(ArtifactFile(name, content_type, data))
        return artifacts

    def _collect_tables(self, directory: Path, items: list[dict[str, str]]) -> list[TableFile]:
        """The tables the run saved. The file name follows from the table's name, so the
        report cannot point anywhere else."""
        tables = []
        for item in items[: self._limits.max_tables]:
            name = str(item.get("name", ""))
            path = directory / table_filename(name)
            if (
                not TABLE_NAME.match(name)
                or not path.is_file()
                or path.stat().st_size > self._limits.max_table_bytes
            ):
                logger.warning("executor_table_skipped", table=name[:60])
                continue
            data = path.read_bytes()
            if not is_parquet(data):
                logger.warning("executor_table_rejected", table=name)
                continue
            tables.append(TableFile(name, table_description(item.get("description", "")), data))
        return tables

    @staticmethod
    def _child_env(workdir: Path) -> dict[str, str]:
        env = {key: os.environ[key] for key in _PASSTHROUGH_ENV if key in os.environ}
        env.update(
            {
                "HOME": str(workdir),
                "USERPROFILE": str(workdir),  # Path.home() on Windows
                "TMPDIR": str(workdir),
                "TEMP": str(workdir),
                "TMP": str(workdir),
                "MPLBACKEND": "Agg",
                "MPLCONFIGDIR": str(workdir / ".matplotlib"),
                # Altair resolves a cache directory on import; keep it in the scratch dir.
                "XDG_CACHE_HOME": str(workdir / ".cache"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONIOENCODING": "utf-8",
                # One thread each and the system allocator keep the address space small
                # enough for RLIMIT_AS; jemalloc and BLAS thread pools reserve a lot.
                "OMP_NUM_THREADS": "1",
                "OPENBLAS_NUM_THREADS": "1",
                "MKL_NUM_THREADS": "1",
                "ARROW_DEFAULT_MEMORY_POOL": "system",
            }
        )
        return env


_Outcome = Literal["done", "timeout", "exited"]
_SESSION_LOST = "The Python session was stopped, so variables from earlier runs are gone."


class SessionClosedError(RuntimeError):
    """Code was sent to a session that has been closed."""


class SubprocessSession:
    """The runs of one answer in one runner process; variables persist between them.

    Datasets are loaded once, when a run first needs them. If the process is lost (a run
    timed out, ran out of memory or crashed), the next run starts a new one, loads every
    dataset again and reports ``session_restarted`` so the agent knows earlier variables
    are gone. Runs are serialised: one session runs one piece of code at a time.
    """

    def __init__(self, executor: SubprocessExecutor) -> None:
        self._executor = executor
        self._runner: _Runner | None = None
        self._datasets: dict[str, Path] = {}
        """Every dataset a run has needed so far (reloaded after a restart)."""
        self._loaded: set[str] = set()
        """Datasets loaded in the current process."""
        self._runs = 0
        self._lost = False
        self._closed = False
        self._lock = threading.Lock()

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        return await anyio.to_thread.run_sync(
            functools.partial(self._execute_blocking, code, dict(datasets), timeout_s, small_groups)
        )

    def _execute_blocking(
        self,
        code: str,
        datasets: dict[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None,
    ) -> ExecutionResult:
        with self._lock:
            if self._closed:
                # Never start a process again: the account may already serve someone else.
                raise SessionClosedError
            self._datasets.update(datasets)
            restarted = self._runner is None and self._lost
            runner = self._runner or self._open()
            self._runs += 1
            run_id = self._runs
            new = {v: p for v, p in self._datasets.items() if v not in self._loaded}
            # The runner creates (and later removes) these: the session's directory belongs
            # to the code's account, where the executor may only read.
            artifacts_dir = runner.workdir / f"artifacts-{run_id}"
            result_path = runner.workdir / f"result-{run_id}.json"
            request = {
                "id": run_id,
                "code": code,
                "datasets": _paths(new),
                "small_groups": small_groups.to_request() if small_groups else None,
                "artifacts_dir": str(artifacts_dir),
                "result_path": str(result_path),
                "cpu_seconds": _cpu_seconds(timeout_s),
            }
            sent = self._send(runner, request)
            outcome = self._wait(runner, run_id, timeout_s) if sent else "exited"
            if outcome == "done" and result_path.exists():
                self._loaded |= set(new)
                result = self._executor._read_result(result_path, artifacts_dir)
            elif outcome == "timeout":
                self._discard()
                result = ExecutionResult(
                    stdout="",
                    error=f"Execution timed out after {timeout_s:g} seconds. {_SESSION_LOST}",
                    timed_out=True,
                )
            else:
                crashed = _crashed(runner)
                self._discard()
                error = f"{crashed.error}\n{_SESSION_LOST}" if crashed.error else _SESSION_LOST
                result = ExecutionResult(stdout="", error=error)
            return dataclasses.replace(result, session_restarted=True) if restarted else result

    def _open(self) -> _Runner:
        executor = self._executor
        runner = executor._take_spare() or executor._start_runner()
        opening = {
            **executor._runner_settings(),
            "mode": "session",
            "session_cpu_seconds": executor._limits.session_cpu_seconds,
        }
        self._runner = runner
        self._loaded = set()
        threading.Thread(target=_read_lines, args=(runner,), daemon=True).start()
        self._send(runner, opening)
        if executor.run_as is None:
            # Locally the spare is shared by every answer: keep one warm. In the sandbox
            # this account belongs to the session until it closes, so no spare is started.
            executor.prepare()
        return runner

    @staticmethod
    def _send(runner: _Runner, message: dict[str, Any]) -> bool:
        stdin = runner.process.stdin
        if stdin is None:
            return False
        try:
            stdin.write(json.dumps(message).encode() + b"\n")
            stdin.flush()
        except (BrokenPipeError, OSError):
            return False  # the process is gone; the caller reports it
        return True

    @staticmethod
    def _wait(
        runner: _Runner, run_id: int, timeout_s: float
    ) -> Literal["done", "timeout", "exited"]:
        deadline = time.monotonic() + timeout_s
        while (remaining := deadline - time.monotonic()) > 0:
            try:
                line = runner.lines.get(timeout=remaining)
            except queue.Empty:
                break
            if line is None:
                return "exited"
            if line == f"done {run_id}":
                return "done"
            # Anything else on the channel was written by the code itself: ignore it.
        return "timeout"

    def _discard(self) -> None:
        """Stop the current process; the next run starts a new one."""
        if self._runner is not None:
            self._stop_and_clean(self._runner)
            self._runner = None
            self._lost = True

    def _stop_and_clean(self, runner: _Runner) -> None:
        _stop(runner)
        self._executor.purge()
        shutil.rmtree(runner.workdir, ignore_errors=True)

    def close(self) -> None:
        """Stop the process and remove everything the session left behind. Final: a closed
        session refuses to run code."""
        with self._lock:
            self._closed = True
            runner, self._runner = self._runner, None
            if runner is None:
                return
            self._stop_and_clean(runner)
            self._executor.prepare()


def _read_lines(runner: _Runner) -> None:
    """Session mode: forward the protocol channel's lines (None when it closes).

    The code runs in the process that writes the channel, so it could flood it: lines are
    cut at ``_MAX_LINE`` bytes and at most ``_MAX_QUEUED`` wait. Past that this thread
    blocks, the pipe fills and the flooding run times out; the server's memory stays
    bounded.
    """
    stdout = runner.process.stdout
    if stdout is not None:
        with contextlib.suppress(OSError, ValueError):
            while raw := stdout.readline(_MAX_LINE):
                runner.lines.put(raw.decode("utf-8", "replace").strip())
    with contextlib.suppress(queue.Full):  # flooded: the run times out instead
        runner.lines.put_nowait(None)


def _count(value: object) -> int:
    """A non-negative count from a report the code could have tampered with."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _paths(datasets: Mapping[str, Path]) -> dict[str, str]:
    return {name: str(path.resolve()) for name, path in datasets.items()}


def _cpu_seconds(timeout_s: float) -> int:
    return max(int(timeout_s) + 1, 1)


def _crashed(runner: _Runner) -> ExecutionResult:
    """The result of a run whose process died before reporting (killed, out of memory)."""
    with contextlib.suppress(subprocess.TimeoutExpired):
        runner.process.wait(timeout=5)
    runner.log.flush()
    log_path = runner.workdir / "process.log"
    tail = (
        log_path.read_bytes()[-2000:].decode("utf-8", "replace").strip()
        if log_path.exists()
        else ""
    )
    returncode = runner.process.returncode
    logger.warning("executor_child_failed", returncode=returncode)
    message = f"The code process exited unexpectedly (exit code {returncode})."
    return ExecutionResult(stdout="", error=f"{message}\n{tail}".strip())


def _stop(runner: _Runner) -> None:
    if runner.process.poll() is None:
        runner.process.kill()
    runner.process.wait()
    for stream in (runner.process.stdin, runner.process.stdout):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()
    runner.log.close()

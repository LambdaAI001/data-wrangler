"""Phase 1 executor: run code in a separate Python process.

THIS IS NOT A SECURITY BOUNDARY. The child runs as the same OS user as the API, can read
any file that user can read (including other processes' environments under /proc), and
has network access. What it does provide is isolation from *accidents*: the API process
never runs the code, a hard timeout kills runaway loops, rlimits cap memory and CPU on
POSIX systems, output is capped, and the child gets an environment with no secrets.
Phase 2 replaces this with a container sandbox behind the same CodeExecutor interface.
"""

import functools
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import anyio
import structlog

from app.core.config import Settings
from app.executor.artifacts import is_acceptable
from app.executor.base import ArtifactFile, ExecutionResult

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

    @classmethod
    def from_settings(cls, settings: Settings) -> "ExecutorLimits":
        return cls(
            memory_bytes=settings.executor_memory_mb * 1024 * 1024,
            max_output_chars=settings.executor_max_output_chars,
            max_artifacts=settings.executor_max_artifacts,
            max_artifact_bytes=settings.executor_max_artifact_bytes,
            eager_load_max_bytes=settings.executor_eager_load_max_bytes,
        )


@dataclass(frozen=True, slots=True)
class RunAs:
    """An unprivileged OS account to run code as (POSIX only; used by the sandbox)."""

    uid: int
    gid: int


# Runs as the code's account after every execution: kills every process that account
# still has (including daemons the code forked) and deletes every file it left in the
# shared temp directories, so nothing survives into the next tenant's run.
_PURGE = """
import os, shutil, signal, sys
try:
    os.kill(-1, signal.SIGKILL)  # every process of this uid except this one
except ProcessLookupError:
    pass
for root in sys.argv[1:]:
    try:
        entries = list(os.scandir(root))
    except OSError:
        continue
    for entry in entries:
        try:
            if entry.stat(follow_symlinks=False).st_uid != os.getuid():
                continue
            if entry.is_dir(follow_symlinks=False):
                shutil.rmtree(entry.path, ignore_errors=True)
            else:
                os.unlink(entry.path)
        except OSError:
            pass
"""


class SubprocessExecutor:
    """Runs each execution in a fresh ``python -I`` process in its own temp directory.

    With ``run_as`` (inside the sandbox container, whose server runs as a capability-
    restricted root) the code runs as that account instead, cannot read the server's
    files or environment, and is purged after every run.
    """

    def __init__(
        self, limits: ExecutorLimits, python: str = sys.executable, run_as: RunAs | None = None
    ) -> None:
        self._limits = limits
        self._python = python
        self._run_as = run_as

    async def execute(
        self, code: str, datasets: Mapping[str, Path], timeout_s: float
    ) -> ExecutionResult:
        # subprocess.run in a worker thread (rather than asyncio subprocesses) works on every
        # event loop, including the selector loop uvicorn uses on Windows with --reload.
        return await anyio.to_thread.run_sync(
            functools.partial(self._execute_blocking, code, dict(datasets), timeout_s)
        )

    def _execute_blocking(
        self, code: str, datasets: dict[str, Path], timeout_s: float
    ) -> ExecutionResult:
        workdir = Path(tempfile.mkdtemp(prefix="bella-exec-"))
        if self._run_as is not None:
            workdir.chmod(0o755)  # the server must still read results once it hands it over
        try:
            return self._run_in(workdir, code, datasets, timeout_s)
        finally:
            self.purge()
            shutil.rmtree(workdir, ignore_errors=True)

    def _run_in(
        self, workdir: Path, code: str, datasets: dict[str, Path], timeout_s: float
    ) -> ExecutionResult:
        artifacts_dir = workdir / "artifacts"
        artifacts_dir.mkdir()
        result_path = workdir / "result.json"
        request_path = workdir / "request.json"
        request_path.write_text(
            json.dumps(
                {
                    "code": code,
                    "datasets": {name: str(path.resolve()) for name, path in datasets.items()},
                    "artifacts_dir": str(artifacts_dir),
                    "result_path": str(result_path),
                    "memory_bytes": self._limits.memory_bytes,
                    "cpu_seconds": max(int(timeout_s) + 1, 1),
                    "max_output_chars": self._limits.max_output_chars,
                    "max_artifacts": self._limits.max_artifacts,
                    "max_artifact_bytes": self._limits.max_artifact_bytes,
                    "max_chart_rows": self._limits.max_chart_rows,
                    "eager_load_max_bytes": self._limits.eager_load_max_bytes,
                }
            ),
            encoding="utf-8",
        )
        log_path = workdir / "process.log"
        try:
            with log_path.open("wb") as log:
                if self._run_as is not None:
                    # Hand the directory over only after the server's own files exist.
                    _hand_over([artifacts_dir, workdir], self._run_as)
                completed = subprocess.run(  # noqa: S603  (fixed argv, no shell)
                    [self._python, "-I", str(_RUNNER), str(request_path)],
                    cwd=workdir,
                    env=self._child_env(workdir),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=timeout_s,
                    check=False,
                    **self._identity(),
                )
        except subprocess.TimeoutExpired:
            return ExecutionResult(
                stdout="", error=f"Execution timed out after {timeout_s:g} seconds.", timed_out=True
            )

        if not result_path.exists():
            # Killed (e.g. by the memory limit) or exited before reporting.
            tail = log_path.read_bytes()[-2000:].decode("utf-8", "replace").strip()
            logger.warning("executor_child_failed", returncode=completed.returncode)
            message = f"The code process exited unexpectedly (exit code {completed.returncode})."
            return ExecutionResult(stdout="", error=f"{message}\n{tail}".strip())

        report = json.loads(result_path.read_text(encoding="utf-8"))
        return ExecutionResult(
            stdout=report["stdout"],
            error=report["error"],
            artifacts=self._collect_artifacts(artifacts_dir, report["artifacts"]),
            output_truncated=report["output_truncated"],
        )

    def _identity(self) -> dict[str, Any]:
        if self._run_as is None:
            return {}
        return {"user": self._run_as.uid, "group": self._run_as.gid, "extra_groups": []}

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
                [self._python, "-I", "-c", _PURGE, *roots],
                env={"PATH": os.environ.get("PATH", "")},
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=30,
                check=False,
                **self._identity(),
            )
        except subprocess.TimeoutExpired:
            logger.error("executor_purge_timed_out")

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


def _hand_over(paths: list[Path], run_as: RunAs) -> None:
    if sys.platform == "win32":
        raise RuntimeError("Running code as another user is only supported on POSIX systems.")
    for path in paths:
        os.chown(path, run_as.uid, run_as.gid)

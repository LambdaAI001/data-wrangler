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

import anyio
import structlog

from app.core.config import Settings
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

    @classmethod
    def from_settings(cls, settings: Settings) -> "ExecutorLimits":
        return cls(
            memory_bytes=settings.executor_memory_mb * 1024 * 1024,
            max_output_chars=settings.executor_max_output_chars,
            max_artifacts=settings.executor_max_artifacts,
            max_artifact_bytes=settings.executor_max_artifact_bytes,
        )


class SubprocessExecutor:
    """Runs each execution in a fresh ``python -I`` process in its own temp directory."""

    def __init__(self, limits: ExecutorLimits, python: str = sys.executable) -> None:
        self._limits = limits
        self._python = python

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
        try:
            return self._run_in(workdir, code, datasets, timeout_s)
        finally:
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
                }
            ),
            encoding="utf-8",
        )
        log_path = workdir / "process.log"
        try:
            with log_path.open("wb") as log:
                completed = subprocess.run(  # noqa: S603  (fixed argv, no shell)
                    [self._python, "-I", str(_RUNNER), str(request_path)],
                    cwd=workdir,
                    env=self._child_env(workdir),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=timeout_s,
                    check=False,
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

    def _collect_artifacts(self, directory: Path, names: list[str]) -> list[ArtifactFile]:
        artifacts = []
        for name in names[: self._limits.max_artifacts]:
            path = directory / Path(name).name
            if not path.is_file() or path.stat().st_size > self._limits.max_artifact_bytes:
                logger.warning("executor_artifact_skipped", filename=name)
                continue
            artifacts.append(ArtifactFile(name, "image/png", path.read_bytes()))
        return artifacts

    @staticmethod
    def _child_env(workdir: Path) -> dict[str, str]:
        env = {key: os.environ[key] for key in _PASSTHROUGH_ENV if key in os.environ}
        env.update(
            {
                "HOME": str(workdir),
                "TMPDIR": str(workdir),
                "TEMP": str(workdir),
                "TMP": str(workdir),
                "MPLBACKEND": "Agg",
                "MPLCONFIGDIR": str(workdir / ".matplotlib"),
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

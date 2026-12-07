"""Matplotlib's font cache, built once and copied into every run's directory.

Each run has its own MPLCONFIGDIR, so without this every run rebuilds the cache on
import (close to a second). The cache lists only the system's fonts: it is built by the
executor's own trusted process and holds nothing from any run.
"""

import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

_BUILD = "import matplotlib.font_manager"


class FontCache:
    def __init__(self, python: str) -> None:
        self._python = python
        self._directory: Path | None = None
        self._failed = False
        self._lock = threading.Lock()

    def copy_into(self, config_dir: Path) -> list[Path]:
        """Fill ``config_dir`` (created here) with the cache; returns every path made, so
        the caller can hand them over. Without a cache the directory is left empty."""
        config_dir.mkdir()
        source = self._built()
        made = [config_dir]
        if source is not None:
            for item in source.iterdir():
                if item.is_file():
                    target = config_dir / item.name
                    shutil.copyfile(item, target)
                    made.append(target)
        return made

    def remove(self) -> None:
        with self._lock:
            directory, self._directory = self._directory, None
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)

    def _built(self) -> Path | None:
        with self._lock:
            if self._directory is None and not self._failed:
                self._directory = self._build()
                self._failed = self._directory is None
            return self._directory

    def _build(self) -> Path | None:
        directory = Path(tempfile.mkdtemp(prefix="bella-fonts-"))
        directory.chmod(0o755)
        env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT") if key in os.environ}
        env.update({"MPLCONFIGDIR": str(directory), "MPLBACKEND": "Agg"})
        try:
            completed = subprocess.run(  # noqa: S603  (fixed argv, no shell, no user input)
                [self._python, "-I", "-c", _BUILD],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired:
            completed = None
        if completed is None or completed.returncode != 0:
            # Runs still work, only slower: each builds its own cache.
            logger.warning("executor_font_cache_failed")
            shutil.rmtree(directory, ignore_errors=True)
            return None
        return directory

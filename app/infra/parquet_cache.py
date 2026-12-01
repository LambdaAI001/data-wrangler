"""A worker-local disk cache of dataset Parquet files.

Parquet objects are immutable: a storage key is written once and never changed (a new
upload gets a new key). So a cached file never goes stale, and each worker downloads a
dataset once instead of on every question asked about it.
"""

import functools
import os
import uuid
from collections import defaultdict
from pathlib import Path

import anyio
import structlog

from app.infra.storage import ObjectStore

logger = structlog.get_logger(__name__)


class ParquetCache:
    def __init__(self, storage: ObjectStore, directory: Path, max_bytes: int) -> None:
        self._storage = storage
        self._directory = directory
        self._max_bytes = max_bytes
        self._locks: defaultdict[str, anyio.Lock] = defaultdict(anyio.Lock)
        directory.mkdir(parents=True, exist_ok=True)

    async def get(self, key: str) -> Path:
        """A local path holding ``key``; downloaded once even if requested concurrently."""
        path = self._directory / f"{uuid.uuid5(uuid.NAMESPACE_URL, key).hex}.parquet"
        async with self._locks[key]:
            if await anyio.Path(path).exists():
                # Touch on use, so eviction removes the least recently used files.
                await anyio.to_thread.run_sync(os.utime, path)
                return path
            partial = path.with_suffix(f".{uuid.uuid4().hex}.part")
            try:
                await self._storage.download_file(key, partial)
                await anyio.Path(partial).rename(path)  # atomic: readers never see half a file
            finally:
                if await anyio.Path(partial).exists():
                    await anyio.Path(partial).unlink()
        await anyio.to_thread.run_sync(functools.partial(self._evict, keep=path))
        return path

    def _evict(self, keep: Path) -> None:
        files = sorted(
            (p for p in self._directory.glob("*.parquet") if p != keep),
            key=lambda p: p.stat().st_mtime,
        )
        total = sum(p.stat().st_size for p in files) + keep.stat().st_size
        for victim in files:  # oldest first
            if total <= self._max_bytes:
                break
            size = victim.stat().st_size
            # A file still being read by running code is safe to unlink on POSIX.
            victim.unlink(missing_ok=True)
            total -= size
            logger.info("parquet_cache_evicted", file=victim.name, size_bytes=size)

"""A conversation turn's events, carried from the worker to the API through Redis Streams.

A stream (unlike pub/sub) keeps its events: the API can start reading after the worker
has started writing without losing anything, and a client that reconnects can replay a
turn from the beginning while it is retained.
"""

import json
import time
from collections.abc import AsyncIterator
from typing import Any, cast

from redis.asyncio import Redis

Event = tuple[str, dict[str, Any]]

_SLICE_MS = 1000


class TurnEvents:
    def __init__(
        self, redis: Redis, *, prefix: str = "bella:turn", retention_s: int = 3600
    ) -> None:
        self._redis = redis
        self._prefix = prefix
        self._retention_s = retention_s

    def _key(self, turn_id: str) -> str:
        return f"{self._prefix}:{turn_id}"

    async def publish(self, turn_id: str, event: str, data: dict[str, Any]) -> None:
        key = self._key(turn_id)
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.xadd(key, {"e": event, "d": json.dumps(data)}, maxlen=10_000, approximate=True)
            pipe.expire(key, self._retention_s)
            await pipe.execute()

    async def request_stop(self, turn_id: str) -> None:
        """Ask the worker answering this turn to stop (see app.services.turn_stop)."""
        await self._redis.set(f"{self._key(turn_id)}:stop", "1", ex=self._retention_s)

    async def stop_requested(self, turn_id: str) -> bool:
        return bool(await self._redis.exists(f"{self._key(turn_id)}:stop"))

    async def exists(self, turn_id: str) -> bool:
        return bool(await self._redis.exists(self._key(turn_id)))

    async def read(self, turn_id: str, *, block_s: float) -> AsyncIterator[Event | None]:
        """Yield events from the start until ``done``. ``None`` means nothing arrived for
        ``block_s`` seconds (time for a heartbeat or a timeout check)."""
        key = self._key(turn_id)
        last_id = "0-0"
        idle_since = time.monotonic()
        while True:
            # Block in short slices: a blocking read longer than the client's socket
            # timeout (redis-py defaults to 5 s) fails with a TimeoutError.
            batches = await self._redis.xread({key: last_id}, block=_SLICE_MS, count=100)
            if not batches:
                if time.monotonic() - idle_since >= block_s:
                    idle_since = time.monotonic()
                    yield None
                continue
            idle_since = time.monotonic()
            for _, entries in cast(list[tuple[str, list[tuple[str, dict[str, str]]]]], batches):
                for entry_id, fields in entries:
                    last_id = entry_id
                    event = fields["e"]
                    yield event, json.loads(fields["d"])
                    if event == "done":
                        return

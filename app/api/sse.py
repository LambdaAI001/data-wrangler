"""Server-Sent Events for streamed agent turns."""

import json
import time
from collections.abc import AsyncIterator
from typing import Any, Protocol

import structlog
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)

StreamItem = tuple[str, dict[str, Any]]

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",  # stop nginx-style proxies from buffering the stream
}


class EventSource(Protocol):
    def read(self, turn_id: str, *, block_s: float) -> AsyncIterator[StreamItem | None]: ...


def encode_event(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


async def relay_turn(
    events: EventSource,
    turn_id: str,
    first: StreamItem | None,
    *,
    heartbeat_s: float,
    give_up_after_s: float,
) -> AsyncIterator[str]:
    """Relay a turn's events to the client until ``done``.

    A comment line goes out whenever nothing has happened for ``heartbeat_s`` seconds, so
    proxies keep long-running streams open. If the turn has not finished after
    ``give_up_after_s`` (no worker picked it up, say), the stream ends with an error; the
    turn itself is unaffected and its outcome will still be saved.
    """
    if first is not None:
        yield encode_event(*first)
    deadline = time.monotonic() + give_up_after_s
    try:
        async for item in events.read(turn_id, block_s=heartbeat_s):
            if item is not None:
                yield encode_event(*item)
                if item[0] == "done":
                    return
                continue
            if time.monotonic() > deadline:
                yield encode_event(
                    "error",
                    {
                        "code": "stream_timeout",
                        "message": "The answer is taking longer than expected. "
                        "Reopen the conversation later to see it.",
                    },
                )
                yield encode_event("done", {})
                return
            yield ": keep-alive\n\n"
    except RedisError:
        logger.exception("turn_stream_failed", turn_id=turn_id)
        yield encode_event(
            "error",
            {
                "code": "stream_unavailable",
                "message": "Live updates are unavailable. "
                "Reopen the conversation to see the answer.",
            },
        )
        yield encode_event("done", {})

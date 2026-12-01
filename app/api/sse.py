"""Server-Sent Events encoding for streamed agent turns."""

import json
from collections.abc import AsyncIterator
from typing import Any

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream

StreamItem = tuple[str, dict[str, Any]]

SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",  # stop nginx-style proxies from buffering the stream
}


def encode_event(event: str, data: dict[str, Any]) -> str:
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


async def event_stream(
    first: StreamItem,
    items: MemoryObjectReceiveStream[StreamItem],
    heartbeat_s: float,
) -> AsyncIterator[str]:
    """Yield ``first``, then every item until the sender closes the stream.

    A comment line is sent when nothing has happened for ``heartbeat_s`` seconds, so idle
    connections are not dropped by proxies while the agent runs long code.
    """
    async with items:
        yield encode_event(*first)
        while True:
            with anyio.move_on_after(heartbeat_s) as idle:
                try:
                    item = await items.receive()
                except anyio.EndOfStream:
                    return
            if idle.cancelled_caught:
                yield ": keep-alive\n\n"
                continue
            yield encode_event(*item)

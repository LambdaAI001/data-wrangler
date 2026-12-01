"""SSE encoding and relaying a turn's events (heartbeats, timeouts, failures)."""

import json
from collections.abc import AsyncIterator

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.api.sse import StreamItem, encode_event, relay_turn

pytestmark = pytest.mark.anyio


def test_event_is_encoded_as_named_sse_with_json_data() -> None:
    encoded = encode_event("tool_call", {"code": "print('ü')\nx = 1"})

    event_line, data_line, blank, end = encoded.split("\n")
    assert event_line == "event: tool_call"
    assert json.loads(data_line.removeprefix("data: ")) == {"code": "print('ü')\nx = 1"}
    assert (blank, end) == ("", "")  # JSON escapes newlines, so data stays on one line


class ScriptedEvents:
    """An event source that yields a script; ``None`` stands for an idle interval."""

    def __init__(self, *script: StreamItem | Exception | None) -> None:
        self._script = script

    async def read(self, turn_id: str, *, block_s: float) -> AsyncIterator[StreamItem | None]:
        for item in self._script:
            if isinstance(item, Exception):
                raise item
            yield item
            if item is not None and item[0] == "done":
                return  # like the real reader
        while True:  # a turn that never finishes
            yield None


async def _relay(events: ScriptedEvents, give_up_after_s: float = 60) -> list[str]:
    return [
        chunk
        async for chunk in relay_turn(
            events,
            "turn-1",
            ("message_start", {"id": 1}),
            heartbeat_s=0.01,
            give_up_after_s=give_up_after_s,
        )
    ]


async def test_relays_events_with_heartbeats_until_done() -> None:
    chunks = await _relay(
        ScriptedEvents(None, ("tool_call", {"tool": "run_python"}), None, ("done", {}))
    )

    assert chunks[0].startswith("event: message_start")
    assert chunks[1] == ": keep-alive\n\n"
    assert chunks[2].startswith("event: tool_call")
    assert chunks[-1].startswith("event: done")


async def test_gives_up_on_a_turn_that_never_finishes() -> None:
    chunks = await _relay(ScriptedEvents(), give_up_after_s=0)

    assert "stream_timeout" in chunks[-2]
    assert chunks[-1].startswith("event: done")


async def test_redis_failure_ends_the_stream_with_an_error() -> None:
    chunks = await _relay(ScriptedEvents(RedisConnectionError("redis down")))

    assert "stream_unavailable" in chunks[-2]
    assert "redis down" not in "".join(chunks)
    assert chunks[-1].startswith("event: done")

"""SSE encoding, the event stream (heartbeats, end of stream) and background tasks."""

import json
import math

import anyio
import anyio.lowlevel
import pytest

from app.api.sse import StreamItem, encode_event, event_stream
from app.services.background import BackgroundTasks

pytestmark = pytest.mark.anyio


def test_event_is_encoded_as_named_sse_with_json_data() -> None:
    encoded = encode_event("tool_call", {"code": "print('ü')\nx = 1"})

    event_line, data_line, blank, end = encoded.split("\n")
    assert event_line == "event: tool_call"
    assert json.loads(data_line.removeprefix("data: ")) == {"code": "print('ü')\nx = 1"}
    assert (blank, end) == ("", "")  # JSON escapes newlines, so data stays on one line


async def test_stream_sends_heartbeats_while_idle_then_ends() -> None:
    sender, receiver = anyio.create_memory_object_stream[StreamItem](math.inf)
    chunks: list[str] = []

    async def produce() -> None:
        async with sender:
            await anyio.sleep(0.25)
            await sender.send(("done", {}))

    async with anyio.create_task_group() as tg:
        tg.start_soon(produce)
        async for chunk in event_stream(("message_start", {}), receiver, heartbeat_s=0.05):
            chunks.append(chunk)

    assert chunks[0].startswith("event: message_start")
    assert ": keep-alive\n\n" in chunks
    assert chunks[-1].startswith("event: done")


async def test_failing_background_task_does_not_break_others() -> None:
    finished = anyio.Event()

    async def explode() -> None:
        raise RuntimeError("boom")

    async def succeed() -> None:
        finished.set()

    async with anyio.create_task_group() as tg:
        background = BackgroundTasks(tg)
        background.spawn(explode, name="explode")
        background.spawn(succeed, name="succeed")
        await background.shutdown(grace_s=1)

    assert finished.is_set()
    assert background.active == 0


async def test_shutdown_cancels_tasks_after_grace_period() -> None:
    cancelled = False

    async def forever() -> None:
        nonlocal cancelled
        try:
            await anyio.sleep_forever()
        except anyio.get_cancelled_exc_class():
            cancelled = True
            raise

    with anyio.fail_after(5):
        async with anyio.create_task_group() as tg:
            background = BackgroundTasks(tg)
            background.spawn(forever, name="forever")
            await anyio.lowlevel.checkpoint()
            await background.shutdown(grace_s=0.05)

    assert cancelled

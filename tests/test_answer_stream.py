"""Streaming the answer text: coalescing, resets and ordering in AnswerStream."""

import pytest
from haystack.dataclasses import StreamingChunk

from app.agent.events import (
    AgentEvent,
    ToolCallEvent,
)
from app.agent.streaming import AnswerStream
from tests.streaming_fakes import (
    Clock,
    Recorder,
    deltas,
    drafts,
    kinds,
    result_chunk,
    text,
    tool_chunk,
)

pytestmark = pytest.mark.anyio

pytestmark = pytest.mark.anyio


async def test_deltas_are_coalesced_by_time_and_size_with_a_final_flush() -> None:
    clock, sent = Clock(), Recorder()
    stream = AnswerStream(sent, flush_interval_s=0.075, flush_chars=10, clock=clock)

    await stream.on_chunk(text("Hel"))  # the first text goes out at once
    await stream.on_chunk(text("lo"))
    await stream.on_chunk(text(", "))
    clock.now += 0.05
    await stream.on_chunk(text("wor"))
    assert deltas(sent.events) == ["Hel"]

    clock.now += 0.03  # 80 ms since the last flush
    await stream.on_chunk(text("ld"))
    assert deltas(sent.events) == ["Hel", "lo, world"]

    await stream.on_chunk(text("0123456789"))  # ten characters: flushed by size
    await stream.on_chunk(text("!"))
    assert deltas(sent.events) == ["Hel", "lo, world", "0123456789"]

    await stream.flush()
    await stream.flush()  # nothing pending: no empty delta
    assert deltas(sent.events) == ["Hel", "lo, world", "0123456789", "!"]
    assert kinds(sent.events) == ["delta"] * 4


async def test_empty_usage_and_reasoning_chunks_are_not_streamed() -> None:
    sent = Recorder()
    stream = AnswerStream(sent)

    await stream.on_chunk(StreamingChunk(content="", meta={"model": "m", "usage": {"x": 1}}))
    await stream.flush()

    assert sent.events == []


async def test_text_before_a_tool_call_is_flushed_then_reset() -> None:
    clock, sent = Clock(), Recorder()
    stream = AnswerStream(sent, clock=clock)

    await stream.on_chunk(text("Let me "))
    await stream.on_chunk(text("check."))  # buffered (same instant)
    await stream.on_chunk(tool_chunk('{"code": "SECRET_CODE"}'))
    await stream.on_chunk(text("text after the call, same reply"))
    await stream.on_chunk(result_chunk())
    clock.now += 1
    await stream.on_chunk(text("Answer."))
    await stream.flush()

    assert kinds(sent.events) == ["delta", "delta", "reset", "delta"]
    assert drafts(sent.events) == ["Let me check.", "Answer."]
    assert not any("SECRET_CODE" in d for d in deltas(sent.events))


async def test_tool_call_without_streamed_text_sends_no_reset() -> None:
    sent = Recorder()
    stream = AnswerStream(sent)

    await stream.on_chunk(tool_chunk())
    await stream.emit(ToolCallEvent(call_id="c1", tool="run_python", arguments={}))

    assert kinds(sent.events) == ["tool_call"]


async def test_tool_events_close_the_draft_first() -> None:
    clock, sent = Clock(), Recorder()
    stream = AnswerStream(sent, clock=clock)
    await stream.on_chunk(text("Narration "))
    await stream.on_chunk(text("pending"))

    await stream.emit(ToolCallEvent(call_id="c1", tool="run_python", arguments={}))

    assert kinds(sent.events) == ["delta", "delta", "reset", "tool_call"]
    assert drafts(sent.events)[0] == "Narration pending"


async def test_reset_drops_pending_text_and_resets_only_when_text_was_sent() -> None:
    clock, sent = Clock(), Recorder()
    stream = AnswerStream(sent, clock=clock)

    await stream.reset()
    assert sent.events == []

    await stream.on_chunk(text("Sent "))
    await stream.on_chunk(text("pending"))
    await stream.reset()
    await stream.flush()

    assert kinds(sent.events) == ["delta", "reset"]
    assert deltas(sent.events) == ["Sent "]


async def test_a_different_model_taking_over_resets_the_draft() -> None:
    clock, sent = Clock(), Recorder()
    stream = AnswerStream(sent, clock=clock)

    await stream.on_chunk(text("Primary ", model="primary"))
    await stream.on_chunk(text("half", model="primary"))  # pending, then dropped
    await stream.on_chunk(text("Fallback answer.", model="fallback"))
    await stream.flush()

    assert kinds(sent.events) == ["delta", "reset", "delta"]
    assert drafts(sent.events) == ["Primary ", "Fallback answer."]


async def test_a_failing_emitter_stops_streaming_without_raising() -> None:
    calls = 0

    async def broken(event: AgentEvent) -> None:
        nonlocal calls
        calls += 1
        raise ConnectionError("redis down")

    stream = AnswerStream(broken)
    await stream.on_chunk(text("a"))
    await stream.on_chunk(text("b"))
    await stream.flush()
    await stream.reset()

    assert calls == 1


# --- AgentService -------------------------------------------------------------------

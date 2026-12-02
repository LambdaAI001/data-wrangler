"""Streaming the answer text: coalescing, resets, ordering, and the turn's SSE events."""

import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage, StreamingChunk, ToolCallDelta, ToolCallResult
from haystack.dataclasses.chat_message import ToolCall

from app.agent.events import (
    AgentEvent,
    AnswerDeltaEvent,
    AnswerResetEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError
from app.agent.streaming import AnswerStream
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult
from app.services.conversations import Turn
from app.services.turns import TurnRunner
from tests.fakes import FakeExecutor, FakeStorage, answer, tool_call
from tests.streaming_fakes import FailsMidStream, StreamingScriptedGenerator

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class Recorder:
    def __init__(self) -> None:
        self.events: list[AgentEvent] = []

    async def __call__(self, event: AgentEvent) -> None:
        self.events.append(event)


def text(content: str, model: str = "m") -> StreamingChunk:
    return StreamingChunk(content=content, index=0, meta={"model": model})


def tool_chunk(arguments: str = '{"code": "print(42)"}') -> StreamingChunk:
    delta = ToolCallDelta(index=0, tool_name="run_python", arguments=arguments, id="c1")
    return StreamingChunk(content="", index=0, tool_calls=[delta], start=True)


def result_chunk() -> StreamingChunk:
    origin = ToolCall(tool_name="run_python", arguments={}, id="c1")
    return StreamingChunk(
        content="",
        index=0,
        tool_call_result=ToolCallResult(result="42", origin=origin, error=False),
    )


def kinds(events: list[AgentEvent]) -> list[str]:
    names = {
        AnswerDeltaEvent: "delta",
        AnswerResetEvent: "reset",
        ToolCallEvent: "tool_call",
        ToolResultEvent: "tool_result",
    }
    return [names.get(type(e), type(e).__name__) for e in events]


def deltas(events: list[AgentEvent]) -> list[str]:
    return [e.text for e in events if isinstance(e, AnswerDeltaEvent)]


def drafts(events: list[AgentEvent]) -> list[str]:
    """The text of each draft: the deltas between resets (the last one is still open)."""
    out = [""]
    for event in events:
        if isinstance(event, AnswerDeltaEvent):
            out[-1] += event.text
        elif isinstance(event, AnswerResetEvent):
            out.append("")
    return out


# --- AnswerStream -------------------------------------------------------------------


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


async def _ask(
    settings: Settings, generator: Any, *results: ExecutionResult
) -> tuple[AgentOutcome, list[AgentEvent]]:
    sent = Recorder()

    async def record(file: ArtifactFile) -> Artifact:
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    service = AgentService(
        settings, cast(ChatGenerator, generator), FakeExecutor(*results), FakeStorage()
    )
    outcome = await service.answer(
        "What was net worth in 2007?", history=[], datasets=[], record_artifact=record, emit=sent
    )
    return outcome, sent.events


def _narrated_tool_call(narration: str, code: str) -> ChatMessage:
    call = tool_call("run_python", code=code)
    return ChatMessage.from_assistant(narration, tool_calls=call.tool_calls, meta=call.meta)


async def test_agent_streams_narration_resets_before_tools_then_streams_answer(
    settings: Settings,
) -> None:
    final = "Net worth was **NZ$949,278m** in 2007. " * 8  # long enough to flush by size
    generator = StreamingScriptedGenerator(
        [_narrated_tool_call("I'll compute it.", "print(SECRET_CODE)"), answer(final)]
    )

    outcome, events = await _ask(settings, generator, ExecutionResult(stdout="949278"))

    first_tool = kinds(events).index("tool_call")
    assert kinds(events)[first_tool - 1] == "reset"
    assert set(kinds(events)[: first_tool - 1]) == {"delta"}
    assert kinds(events)[first_tool : first_tool + 2] == ["tool_call", "tool_result"]
    assert set(kinds(events)[first_tool + 2 :]) == {"delta"}
    assert drafts(events) == ["I'll compute it.", final]
    assert outcome.answer == final.strip()  # the final answer is unchanged
    assert not any("SECRET_CODE" in d for d in deltas(events))


async def test_agent_resets_the_draft_when_it_reprompts_for_verification(
    settings: Settings,
) -> None:
    generator = StreamingScriptedGenerator(
        [
            answer("About 900 billion."),
            tool_call("run_python", code="print(1)"),
            answer("Verified: NZ$949,278m."),
        ]
    )

    outcome, events = await _ask(settings, generator)

    assert outcome.reprompted
    assert outcome.answer == "Verified: NZ$949,278m."
    assert kinds(events)[: kinds(events).index("tool_call")][-1] == "reset"
    assert drafts(events) == ["About 900 billion.", "Verified: NZ$949,278m."]


async def test_agent_resets_when_the_fallback_model_takes_over_mid_answer(
    settings: Settings,
) -> None:
    primary = StreamingScriptedGenerator(
        [
            FailsMidStream("The primary started to ans", RuntimeError("stream broke"), "primary"),
            FailsMidStream("", RuntimeError("429"), "primary"),
        ]
    )
    fallback = StreamingScriptedGenerator(
        [tool_call("run_python", model="fallback", code="1"), answer("Done.", model="fallback")]
    )
    generator = FallbackChatGenerator(chat_generators=[primary, fallback])

    outcome, events = await _ask(settings, generator)

    assert outcome.answer == "Done."
    assert outcome.model == "fallback"
    assert kinds(events)[:3] == ["delta", "reset", "tool_call"]
    assert drafts(events)[-1] == "Done."


async def test_agent_step_limit_leaves_no_open_draft(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_max_steps": 2})
    generator = StreamingScriptedGenerator(
        [_narrated_tool_call("Trying.", "1"), _narrated_tool_call("Again.", "2")]
    )

    outcome, events = await _ask(settings, generator)

    assert not outcome.reprompted
    assert drafts(events)[-1] == ""
    assert kinds(events)[-1] == "tool_result"


# --- TurnRunner -------------------------------------------------------------------


class _StreamThenFail:
    """An AgentService stand-in: streams a draft, then fails."""

    async def answer(self, question: str, **kwargs: Any) -> AgentOutcome:
        await kwargs["emit"](AnswerDeltaEvent("Partial"))
        raise AgentUnavailableError("The language model is unavailable.")


def _no_database() -> Any:
    raise ConnectionError("no database in unit tests")


async def test_turn_maps_draft_events_and_resets_an_open_draft_before_an_error(
    settings: Settings,
) -> None:
    runner = TurnRunner(
        cast(Any, _no_database),
        cast(Any, _StreamThenFail()),
        cast(Any, None),
        cast(Any, None),
        settings,
    )
    turn = Turn(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), 1, "q", [], [])
    sent: list[tuple[str, dict[str, Any]]] = []

    async def send(name: str, data: dict[str, Any]) -> None:
        sent.append((name, data))

    await runner.run(turn, send, "req-1")

    assert sent[:3] == [
        ("answer_delta", {"text": "Partial"}),
        ("answer_reset", {}),
        (
            "error",
            {
                "code": "llm_unavailable",
                "message": "The language model is unavailable.",
                "request_id": "req-1",
            },
        ),
    ]
    assert sent[-1] == ("done", {})

"""Answer streaming through the agent and the turn runner: drafts, resets, SSE events."""

import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.agent.events import (
    AgentEvent,
    AnswerDeltaEvent,
)
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult
from app.services.conversations import Turn
from app.services.turns import TurnRunner
from tests.fakes import FakeExecutor, FakeStorage, answer, tool_call
from tests.streaming_fakes import (
    FailsMidStream,
    Recorder,
    StreamingScriptedGenerator,
    deltas,
    drafts,
    kinds,
)

pytestmark = pytest.mark.anyio

pytestmark = pytest.mark.anyio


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

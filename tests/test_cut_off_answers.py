"""Answers cut off by the output limit are asked for again, never saved as fragments.

Thinking models count their reasoning towards the output limit, so a long answer can stop
after a few words (seen live: 44 characters of an answer were saved as the whole answer).
"""

import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.agent.events import AgentEvent
from app.agent.prompts import CUT_OFF_NOTE, CUT_OFF_PROMPT
from app.agent.service import AgentOutcome, AgentService
from app.agent.usage import add_usage
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult
from tests.fakes import FakeExecutor, FakeStorage, ScriptedChatGenerator, make_dataset, tool_call

pytestmark = pytest.mark.anyio

FULL = "Overall survival was 38.2%, and women survived far more often than men."


def cut_off(text: str) -> ChatMessage:
    return ChatMessage.from_assistant(
        text,
        meta={
            "model": "test-model",
            "finish_reason": "length",
            "usage": {"prompt_tokens": 100, "completion_tokens": 4096},
        },
    )


def finished(text: str) -> ChatMessage:
    return ChatMessage.from_assistant(
        text,
        meta={
            "model": "test-model",
            "finish_reason": "stop",
            "usage": {"prompt_tokens": 120, "completion_tokens": 900},
        },
    )


async def ask(settings: Settings, *replies: ChatMessage) -> tuple[AgentOutcome, Any]:
    generator = ScriptedChatGenerator([tool_call("run_python", code="print(38.2)"), *replies])
    storage = FakeStorage()
    dataset = make_dataset("Titanic", "titanic.parquet")
    storage.objects["titanic.parquet"] = b"PAR1"

    async def record(file: ArtifactFile) -> Artifact:
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def emit(_: AgentEvent) -> None:
        return None

    service = AgentService(
        settings,
        cast(ChatGenerator, generator),
        FakeExecutor(ExecutionResult(stdout="38.2")),
        storage,
    )
    outcome = await service.answer(
        "What was the survival rate?",
        history=[],
        datasets=[dataset],
        record_artifact=record,
        emit=emit,
    )
    return outcome, generator


async def test_a_cut_off_answer_is_asked_for_again_with_more_room(settings: Settings) -> None:
    outcome, generator = await ask(settings, cut_off("Using the saved table (**"), finished(FULL))

    assert outcome.answer == FULL
    retry = generator.calls[-1]
    assert retry[-1].text == CUT_OFF_PROMPT
    assert all(m.text != "Using the saved table (**" for m in retry)  # the fragment is dropped
    assert generator.generation_kwargs[-1]["max_tokens"] == 2 * settings.llm_max_tokens
    # Both attempts are paid for, so both are counted.
    assert outcome.usage.completion_tokens == 5 + 4096 + 900


async def test_an_answer_cut_off_twice_says_so(settings: Settings) -> None:
    outcome, _ = await ask(settings, cut_off("Overall survival was 38.2%"), cut_off(FULL[:40]))

    assert outcome.answer == FULL[:40] + CUT_OFF_NOTE


async def test_a_finished_answer_is_not_asked_for_again(settings: Settings) -> None:
    outcome, generator = await ask(settings, finished(FULL))

    assert outcome.answer == FULL
    assert len(generator.calls) == 2


def test_usage_adds_up_nested_and_keeps_labels() -> None:
    first = {"prompt_tokens": 100, "details": {"cached_tokens": 40}, "model": "a", "x": True}
    second = {"prompt_tokens": 20, "details": {"cached_tokens": 10}, "model": "b"}

    assert add_usage(first, second) == {
        "prompt_tokens": 120,
        "details": {"cached_tokens": 50},
        "model": "b",
        "x": True,
    }
    assert add_usage(None, second) == second
    assert add_usage(first, None) == first

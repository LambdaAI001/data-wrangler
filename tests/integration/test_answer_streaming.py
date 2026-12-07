"""The answer text streams as answer_delta/answer_reset events, live and on replay."""

from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from tests.fakes import FakeExecutor, answer, tool_call
from tests.integration.chat import ask, new_conversation, parse_sse
from tests.integration.live_app import LiveApp
from tests.streaming_fakes import FailsMidStream, StreamingScriptedGenerator

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


def _generator(*replies: ChatMessage | FailsMidStream) -> ChatGenerator:
    return cast(ChatGenerator, StreamingScriptedGenerator(list(replies)))


def _drafts(events: list[tuple[str, dict[str, Any]]]) -> list[str]:
    out = [""]
    for name, data in events:
        if name == "answer_delta":
            out[-1] += data["text"]
        elif name == "answer_reset":
            out.append("")
    return out


async def test_answer_streams_as_deltas_and_replays_them(live: LiveApp) -> None:
    call = tool_call("run_python", code="print(949278)")
    narrated = ChatMessage.from_assistant("Checking.", tool_calls=call.tool_calls, meta=call.meta)
    final = "Net worth was NZ$949,278m."
    generator = _generator(narrated, answer(final))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "Net worth?")
        message_id = events[0][1]["user_message_id"]
        replay = await client.get(
            f"/api/v1/conversations/{conversation_id}/messages/{message_id}/events"
        )
        saved = await client.get(f"/api/v1/conversations/{conversation_id}")

    names = [name for name, _ in events]
    first_tool = names.index("tool_call")
    assert names[0] == "message_start"
    # The short narration before the tool call was held back (nothing erased) and sent as
    # a note for the analysis steps.
    assert "answer_delta" not in names[:first_tool]
    assert ("note", {"text": "Checking."}) in events[:first_tool]
    assert "answer_reset" not in names
    assert names[-2:] == ["answer", "done"]
    assert "answer_delta" in names[first_tool:]
    assert _drafts(events) == [final]
    assert events[-2][1]["content"] == final

    assert replay.status_code == 200
    assert parse_sse(replay.text) == events[1:]
    assert saved.json()["messages"][-1]["content"] == final


async def test_a_draft_is_reset_before_an_error(live: LiveApp) -> None:
    long_draft = "Half an answer, long enough to be shown before the provider fails. " * 4
    generator = _generator(FailsMidStream(long_draft, RuntimeError("provider died")))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "Question?")

    assert [name for name, _ in events] == [
        "message_start",
        "answer_delta",
        "answer_reset",
        "error",
        "done",
    ]
    assert events[3][1]["code"] == "llm_unavailable"


async def test_a_short_draft_cut_off_by_an_error_is_never_shown(live: LiveApp) -> None:
    generator = _generator(FailsMidStream("Half", RuntimeError("provider died")))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "Question?")

    assert [name for name, _ in events] == ["message_start", "error", "done"]

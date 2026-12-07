"""Steering a turn: stopping it, and continuing an analysis cut short by the step limit."""

from typing import Any

import anyio
import pytest
from haystack import component
from haystack.dataclasses import ChatMessage
from httpx import AsyncClient

from app.db.models import WorkspaceRole
from app.services.follow_up_step import CONTINUE_QUESTION
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import ask, new_conversation, scripted
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@component
class _Thinks(ScriptedChatGenerator):
    """A model call that takes far longer than the test: only a stop ends it."""

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage],
        generation_kwargs: dict[str, Any] | None = None,
        tools: Any = None,
        streaming_callback: Any = None,
    ) -> dict[str, list[ChatMessage]]:
        await anyio.sleep(60)
        return {"replies": [answer("too late")]}


async def _question_id(client: AsyncClient, conversation_id: str) -> str:
    """The id of the question once it is saved (the turn is then queued or running)."""
    while True:
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        questions = [m for m in detail["messages"] if m["role"] == "user"]
        if questions:
            return str(questions[-1]["id"])
        await anyio.sleep(0.05)


async def test_stop_cancels_a_running_turn(live: LiveApp) -> None:
    async with live.client(_Thinks([]), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events: list[tuple[str, dict[str, Any]]] = []

        async def question() -> None:
            events.extend(await ask(client, conversation_id, "A long analysis?"))

        with anyio.fail_after(30):  # far less than the model call's 60 s
            async with anyio.create_task_group() as tasks:
                tasks.start_soon(question)
                message_id = await _question_id(client, conversation_id)
                stop = await client.post(
                    f"/api/v1/conversations/{conversation_id}/messages/{message_id}/stop"
                )
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()

    assert stop.status_code == 202
    assert [name for name, _ in events][-2:] == ["error", "done"]
    assert events[-2][1]["code"] == "stopped"
    assert detail["messages"][-1]["error_message"] == "You stopped this answer."


async def test_only_the_author_can_stop_a_turn(live: LiveApp) -> None:
    # Conversations are private, even from other members of the workspace.
    carol = await live.add_user(WorkspaceRole.MEMBER, email="carol@example.com")
    async with live.client(scripted(answer("hi")), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "thanks")
        message_id = events[0][1]["user_message_id"]
    async with live.client(None, as_user=carol) as other:
        response = await other.post(
            f"/api/v1/conversations/{conversation_id}/messages/{message_id}/stop"
        )

    assert response.status_code == 404


async def test_an_answer_cut_short_offers_to_continue_first(live: LiveApp) -> None:
    original = live.settings
    live.settings = original.model_copy(update={"agent_max_steps": 2})
    try:
        model = scripted(
            tool_call("run_python", code="print(1)"),
            tool_call("run_python", code="print(2)"),
            answer("This analysis was not finished. So far: 1 and 2."),
        )
        suggestions = scripted(answer("- Which region grew?\n- Why?\n- What next?"))
        async with live.client(model, FakeExecutor(), follow_ups=suggestions) as client:
            conversation_id = await new_conversation(client)
            events = await ask(client, conversation_id, "Fit everything at once?")
    finally:
        live.settings = original

    follow_ups = dict(events)["follow_ups"]["questions"]
    assert follow_ups == [CONTINUE_QUESTION, "Which region grew?", "Why?"]

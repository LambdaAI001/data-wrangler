"""Around an answer: suggested follow-up questions and helpful / not helpful ratings."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from sqlalchemy import update

from app.core.config import ModelPrice
from app.db.models import Workspace, WorkspaceRole
from app.executor import ExecutionResult
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import answered, ask, new_conversation, scripted
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_follow_ups_are_streamed_and_saved(live: LiveApp) -> None:
    suggestions = scripted(
        answer(
            "- Which year grew fastest?\n2. How does 2025 compare with 2007?\nWhat is the trend?"
        )
    )
    async with live.client(
        answered("Net worth was highest at the end of the period."),
        FakeExecutor(),
        follow_ups=suggestions,
    ) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "What was net worth in 2007?")

        names = [name for name, _ in events]
        assert names[-3:] == ["answer", "follow_ups", "done"]
        follow_ups = events[-2][1]
        expected = [
            "Which year grew fastest?",
            "How does 2025 compare with 2007?",
            "What is the trend?",
        ]
        assert follow_ups == {"message_id": events[-3][1]["message_id"], "questions": expected}
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["follow_ups"] == expected


async def test_failed_follow_ups_do_not_fail_the_turn(live: LiveApp) -> None:
    broken = scripted(RuntimeError("model down"))
    async with live.client(answered("Done."), FakeExecutor(), follow_ups=broken) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "Hello?")

        assert [name for name, _ in events][-2:] == ["answer", "done"]
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["follow_ups"] is None


async def test_no_follow_ups_for_a_reply_that_used_no_data(live: LiveApp) -> None:
    suggestions = ScriptedChatGenerator([answer("- Should never be asked for")])
    async with live.client(
        scripted(answer("Glad that helped. Want it broken down by region?")),
        FakeExecutor(),
        follow_ups=cast(ChatGenerator, suggestions),
    ) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "thank you")

        assert [name for name, _ in events][-2:] == ["answer", "done"]
        assert suggestions.calls == []
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["tool_calls"] in (None, [])


async def test_answer_feedback_can_be_set_changed_and_cleared(live: LiveApp) -> None:
    async with live.client(answered("Done."), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "Hello?")
        message_id = events[-2][1]["message_id"]
        url = f"/api/v1/conversations/{conversation_id}/messages/{message_id}/feedback"

        assert (await client.put(url, json={"rating": 1})).json() == {"rating": 1, "comment": None}
        changed = await client.put(url, json={"rating": -1, "comment": "  Wrong year  "})
        assert changed.json() == {"rating": -1, "comment": "Wrong year"}
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        user_message, assistant = detail["messages"]
        assert assistant["feedback"] == {"rating": -1, "comment": "Wrong year"}
        assert user_message["feedback"] is None

        assert (await client.delete(url)).status_code == 204
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["feedback"] is None

        # Only answers can be rated, and only 1 or -1.
        user_url = url.replace(message_id, user_message["id"])
        assert (await client.put(user_url, json={"rating": 1})).status_code == 404
        assert (await client.put(url, json={"rating": 5})).status_code == 422


async def test_feedback_is_private_to_each_user(live: LiveApp) -> None:
    admin = await live.add_user(WorkspaceRole.ADMIN, "admin@example.com")
    async with live.client(answered("Done."), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        events = await ask(client, conversation_id, "Hello?")
        message_id = events[-2][1]["message_id"]
        url = f"/api/v1/conversations/{conversation_id}/messages/{message_id}/feedback"
        await client.put(url, json={"rating": 1})

    # An admin can read the conversation but sees only their own (absent) rating.
    async with live.client(None, as_user=admin) as admin_client:
        detail = (await admin_client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["feedback"] is None


async def test_follow_up_tokens_and_cost_count_toward_the_answer(live: LiveApp) -> None:
    # A token costs $1 each way, so costs equal token counts.
    price = ModelPrice(input_per_million=1_000_000, output_per_million=1_000_000)
    live.settings = live.settings.model_copy(update={"llm_prices": {"test-model": price}})
    suggestions = scripted(answer("Which year grew fastest?"))
    async with live.client(answered("Done."), FakeExecutor(), follow_ups=suggestions) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "Hello?")

        final = next(data for name, data in events if name == "answer")
        # The answer event reports the agent run alone (30 + 12 tokens)...
        assert (final["prompt_tokens"], final["completion_tokens"]) == (30, 12)
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        saved = detail["messages"][1]
        # ...and the saved answer adds the follow-up call (20 + 7), which budgets sum.
        assert (saved["prompt_tokens"], saved["completion_tokens"]) == (50, 19)
        assert float(saved["cost_usd"]) == 69.0


async def test_follow_ups_are_skipped_once_the_budget_is_spent(live: LiveApp) -> None:
    async with live.session_factory() as session:
        await session.execute(
            update(Workspace)
            .where(Workspace.id == live.workspace_id)
            .values(monthly_token_budget=1)
        )
        await session.commit()
    suggestions = ScriptedChatGenerator([answer("Unused?")])
    async with live.client(
        answered("Done."), FakeExecutor(), follow_ups=cast(ChatGenerator, suggestions)
    ) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "Hello?")

        assert [name for name, _ in events][-2:] == ["answer", "done"]
        assert suggestions.calls == []
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert (
            detail["messages"][1]["prompt_tokens"],
            detail["messages"][1]["completion_tokens"],
        ) == (30, 12)


async def test_answers_keep_where_each_figure_came_from(live: LiveApp) -> None:
    script = scripted(tool_call("run_python", code="print(total)"), answer("Total: 949,278."))
    async with live.client(script, FakeExecutor(ExecutionResult(stdout="949278"))) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "What is the total?")
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()

    final = dict(events)["answer"]
    assert final["unsupported_figures"] == []
    stored = detail["messages"][1]
    run_id = stored["tool_calls"][0]["call_id"]
    assert stored["figures"] == {"sources": {"949278": run_id}, "unsupported": []}


async def test_a_clarifying_question_is_streamed_and_saved_with_its_options(
    live: LiveApp,
) -> None:
    unused = scripted()  # suggestions would fail the test: a question gets none
    asking = scripted(
        tool_call("ask_user", question="Gross or net sales?", options=["Gross", "Net"])
    )
    async with live.client(asking, FakeExecutor(), follow_ups=unused) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "What was revenue?")

        names = [name for name, _ in events]
        assert names[-2:] == ["answer", "done"]
        answered_event = events[-2][1]
        assert answered_event["content"] == "Gross or net sales?"
        assert answered_event["clarification"] == {
            "question": "Gross or net sales?",
            "options": ["Gross", "Net"],
        }
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        reply = detail["messages"][1]
        assert reply["content"] == "Gross or net sales?"
        assert reply["clarification"]["options"] == ["Gross", "Net"]
        assert reply["follow_ups"] is None

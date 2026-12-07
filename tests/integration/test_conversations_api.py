"""Conversations end to end: real Postgres, MinIO and executor; only the LLM is scripted."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from sqlalchemy import update

from app.agent.service import AgentService
from app.db.models import Job, Message, MessageRole, WorkspaceRole
from app.services.artifacts import ArtifactService
from app.services.turns import TurnRunner
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import CHART_CODE, ask, new_conversation, parse_sse, scripted, upload
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_full_turn_streams_events_persists_and_serves_chart(live: LiveApp) -> None:
    generator = scripted(
        tool_call("list_datasets"),
        tool_call("run_python", code=CHART_CODE),
        answer("Household net worth peaked at **2,616,621**.", model="primary-model"),
    )
    async with live.client(generator) as client:
        dataset_id = await upload(client, live)
        conversation_id = await new_conversation(client, [dataset_id])

        events = await ask(client, conversation_id, "What was the peak net worth?")

        names = [name for name, _ in events]
        assert names == [
            "message_start",
            "tool_call",
            "tool_result",
            "tool_call",
            "artifact",
            "tool_result",
            "answer",
            "done",
        ]
        code_call = events[3][1]
        assert code_call["tool"] == "run_python"
        assert code_call["arguments"]["code"] == CHART_CODE
        assert "2616621" in events[5][1]["output"]
        artifact = events[4][1]
        final = events[6][1]
        assert final["content"] == "Household net worth peaked at **2,616,621**."
        assert final["verified"] is True
        assert final["model"] == "primary-model"
        assert final["artifact_ids"] == [artifact["artifact_id"]]

        chart = await client.get(artifact["url"])
        assert chart.status_code == 200
        assert chart.headers["content-type"] == "image/png"
        assert chart.content.startswith(b"\x89PNG")

        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["title"] == "What was the peak net worth?"
        assert detail["dataset_ids"] == [dataset_id]
        user, assistant = detail["messages"]
        assert (user["role"], user["content"]) == ("user", "What was the peak net worth?")
        assert assistant["id"] == final["message_id"]
        assert assistant["model"] == "primary-model"
        assert [call["tool"] for call in assistant["tool_calls"]] == [
            "list_datasets",
            "run_python",
        ]
        assert assistant["artifact_ids"] == [artifact["artifact_id"]]
        assert assistant["prompt_tokens"] == 40


async def test_second_turn_sees_conversation_history(live: LiveApp) -> None:
    scripted = ScriptedChatGenerator(
        [
            tool_call("run_python", code="print(1)"),
            answer("First answer."),
            tool_call("run_python", code="print(2)"),
            answer("Second answer."),
        ]
    )
    async with live.client(cast(ChatGenerator, scripted), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        await ask(client, conversation_id, "First question?")
        await ask(client, conversation_id, "Second question?")

    second_turn_first_call = scripted.calls[2]
    texts = [m.text or "" for m in second_turn_first_call if not m.is_from("system")]
    assert texts[:2] == ["First question?", "First answer."]
    # The new question carries notes on how the first answer was computed (from its saved
    # tool calls), so the model can build on that code instead of starting over.
    assert texts[2].startswith("Second question?")
    assert "How earlier answers in this conversation were computed" in texts[2]
    assert "print(1)" in texts[2]


async def test_llm_failure_streams_error_and_unblocks_the_conversation(live: LiveApp) -> None:
    generator = scripted(
        ConnectionError("provider down"),
        tool_call("run_python", code="print(1)"),
        answer("Recovered."),
    )
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)

        events = await ask(client, conversation_id, "Question?")

        assert [name for name, _ in events] == ["message_start", "error", "done"]
        error = events[1][1]
        assert error["code"] == "llm_unavailable"
        assert "provider down" not in error["message"]
        assert error["request_id"]

        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["error_message"] == error["message"]

        # The failed turn does not block the next one, and is left out of the history.
        retry = await ask(client, conversation_id, "Question again?")
        assert retry[-2][0] == "answer"


async def test_unconfigured_llm_is_rejected_before_saving_anything(live: LiveApp) -> None:
    async with live.client(None) as client:
        conversation_id = await new_conversation(client)

        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Hi"}
        )

        assert response.status_code == 503
        assert response.json()["error"]["code"] == "llm_unavailable"
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"] == []


async def _add_pending_user_message(live: LiveApp, conversation_id: str, age: timedelta) -> None:
    async with live.session_factory() as session:
        message = Message(
            workspace_id=live.workspace_id,
            conversation_id=uuid.UUID(conversation_id),
            position=0,
            role=MessageRole.USER,
            content="still thinking?",
        )
        session.add(message)
        await session.flush()
        await session.execute(
            update(Message)
            .where(Message.id == message.id)
            .values(created_at=datetime.now(UTC) - age)
        )
        await session.commit()


async def test_message_while_answer_pending_is_a_conflict(live: LiveApp) -> None:
    async with live.client(scripted(), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        await _add_pending_user_message(live, conversation_id, timedelta(seconds=1))

        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Hello?"}
        )

        assert response.status_code == 409
        assert response.json()["error"]["code"] == "conflict"


async def test_abandoned_pending_turn_does_not_block_forever(live: LiveApp) -> None:
    generator = scripted(tool_call("run_python", code="print(1)"), answer("ok"))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        stale = timedelta(seconds=live.settings.longest_turn_s + 60)  # deep turns run longer
        await _add_pending_user_message(live, conversation_id, stale)

        events = await ask(client, conversation_id, "Hello again")

        assert events[-2][0] == "answer"


@pytest.mark.parametrize(
    ("content", "status"),
    [("", 422), ("   ", 400), ("x" * 10_001, 400)],
    ids=["empty", "blank", "too-long"],
)
async def test_invalid_messages_are_rejected(live: LiveApp, content: str, status: int) -> None:
    async with live.client(scripted(), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": content}
        )
        assert response.status_code == status


async def test_unknown_conversation_and_datasets_are_not_found(live: LiveApp) -> None:
    async with live.client(scripted(), FakeExecutor()) as client:
        missing = str(uuid.uuid4())

        created = await client.post("/api/v1/conversations", json={"dataset_ids": [missing]})
        assert created.status_code == 404
        assert created.json()["error"]["details"]["dataset_ids"] == [missing]

        for response in (
            await client.get(f"/api/v1/conversations/{missing}"),
            await client.post(f"/api/v1/conversations/{missing}/messages", json={"content": "hi"}),
            await client.get(f"/api/v1/artifacts/{missing}"),
        ):
            assert response.status_code == 404
            assert response.json()["error"]["code"] == "not_found"


async def test_turn_events_can_be_replayed(live: LiveApp) -> None:
    generator = scripted(tool_call("run_python", code="print(1)"), answer("Replayable."))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = await new_conversation(client)
        live_events = await ask(client, conversation_id, "Question?")
        message_id = live_events[0][1]["user_message_id"]

        replay = await client.get(
            f"/api/v1/conversations/{conversation_id}/messages/{message_id}/events"
        )
        unknown = await client.get(
            f"/api/v1/conversations/{conversation_id}/messages/{uuid.uuid4()}/events"
        )

    assert replay.status_code == 200
    replayed = parse_sse(replay.text)
    assert [name for name, _ in replayed] == [name for name, _ in live_events[1:]]
    assert replayed[-2][1]["content"] == "Replayable."
    assert unknown.status_code == 404


async def test_turn_events_are_private_too(live: LiveApp) -> None:
    generator = scripted(tool_call("run_python", code="1"), answer("ok"))
    carol = await live.add_user(WorkspaceRole.MEMBER, "carol@example.com")
    async with live.client(generator, FakeExecutor()) as owner:
        conversation_id = await new_conversation(owner)
        message_id = (await ask(owner, conversation_id, "Q?"))[0][1]["user_message_id"]
    async with live.client(None, as_user=carol) as client:
        response = await client.get(
            f"/api/v1/conversations/{conversation_id}/messages/{message_id}/events"
        )
    assert response.status_code == 404


async def test_turn_interrupted_by_a_dead_worker_is_reported(live: LiveApp) -> None:
    async with live.client(None) as client:
        conversation_id = await new_conversation(client)
    # Simulate a turn whose worker died: the user's message exists, the job was abandoned.
    async with live.session_factory() as session:
        message = Message(
            id=uuid.uuid4(),
            workspace_id=live.workspace_id,
            conversation_id=uuid.UUID(conversation_id),
            position=0,
            role=MessageRole.USER,
            content="Will this be answered?",
        )
        session.add(message)
        await session.commit()
    runner = TurnRunner(
        live.session_factory,
        AgentService(live.settings, None, FakeExecutor(), live.storage),
        ArtifactService(live.session_factory, live.storage),
        live.events,
        live.settings,
    )

    await runner.abandoned(Job(payload={"user_message_id": str(message.id), "request_id": "r1"}))

    async with live.client(None) as client:
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
    assert detail["messages"][1]["error_message"].startswith("The server stopped")
    events = [item async for item in live.events.read(str(message.id), block_s=1) if item]
    assert [name for name, _ in events] == ["error", "done"]
    assert events[0][1]["code"] == "interrupted"


async def test_conversation_exports_as_html_and_docx(live: LiveApp) -> None:
    generator = scripted(
        tool_call("run_python", code=CHART_CODE),
        answer("Household net worth peaked at **2,616,621**."),
    )
    carol = await live.add_user(WorkspaceRole.MEMBER, "carol@example.com")
    async with live.client(generator) as client:
        dataset_id = await upload(client, live)
        conversation_id = await new_conversation(client, [dataset_id])
        await ask(client, conversation_id, "What was the peak net worth?")
        as_html = await client.get(f"/api/v1/conversations/{conversation_id}/export")
        as_docx = await client.get(
            f"/api/v1/conversations/{conversation_id}/export", params={"format": "docx"}
        )
    async with live.client(None, as_user=carol) as client:
        not_hers = await client.get(f"/api/v1/conversations/{conversation_id}/export")

    assert as_html.status_code == 200
    assert as_html.headers["content-type"].startswith("text/html")
    assert 'filename="what-was-the-peak-net-worth.html"' in as_html.headers["content-disposition"]
    page = as_html.text
    assert "<strong>2,616,621</strong>" in page
    assert "data:image/png;base64," in page  # the chart travels inside the file
    assert "pd.to_numeric" in page  # and so does the code behind the number
    assert as_docx.status_code == 200
    assert as_docx.content[:2] == b"PK"  # a .docx is a zip archive
    assert not_hers.status_code == 404

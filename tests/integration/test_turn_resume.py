"""An answer whose worker stops mid-way is finished by the next attempt, from its checkpoint."""

import uuid
from typing import Any, cast

import anyio
import pytest
from haystack import component
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage
from sqlalchemy import select

from app.agent.prompts import RESUMED_NOTE
from app.agent.service import AgentService
from app.db.models import Job, Message, MessageRole, TurnCheckpoint
from app.executor import ExecutionResult
from app.services.artifacts import ArtifactService
from app.services.conversations import TURN_JOB
from app.services.turns import TurnRunner
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import answered, ask, new_conversation
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.anyio, pytest.mark.integration]


@component
class StallsWhenDone:
    """Replays its script, then hangs, like a worker stopped mid-call."""

    def __init__(self, replies: list[ChatMessage]) -> None:
        self._script = ScriptedChatGenerator(replies)
        self._left = len(replies)
        self.stalled = anyio.Event()

    @component.output_types(replies=list[ChatMessage])
    def run(self, messages: list[ChatMessage], **kwargs: Any) -> dict[str, Any]:
        raise NotImplementedError

    @component.output_types(replies=list[ChatMessage])
    async def run_async(self, messages: list[ChatMessage], **kwargs: Any) -> dict[str, Any]:
        if self._left == 0:
            self.stalled.set()
            await anyio.sleep_forever()
        self._left -= 1
        return await self._script.run_async(messages, **kwargs)


def runner(live: LiveApp, generator: Any, executor: FakeExecutor) -> TurnRunner:
    agent = AgentService(
        live.settings,
        cast(ChatGenerator, generator),
        executor,
        live.storage,
        detector=live.detector,
    )
    return TurnRunner(
        live.session_factory,
        agent,
        ArtifactService(live.session_factory, live.storage),
        live.events,
        live.settings,
    )


async def test_a_stopped_answer_is_resumed_and_saved_once(live: LiveApp) -> None:
    async with live.client(None) as client:
        conversation_id = await new_conversation(client)
    question = Message(
        id=uuid.uuid4(),
        workspace_id=live.workspace_id,
        conversation_id=uuid.UUID(conversation_id),
        position=0,
        role=MessageRole.USER,
        content="What is the total?",
    )
    async with live.session_factory() as session:
        session.add(question)
        await session.commit()
    job = Job(kind=TURN_JOB, payload={"user_message_id": str(question.id), "request_id": "r1"})

    # First attempt: one step, then the worker stops (shutdown cancels the turn).
    stalling = StallsWhenDone([tool_call("run_python", code="total = 949278")])
    first = runner(live, stalling, FakeExecutor(ExecutionResult(stdout="")))
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(first.handle, job)
        with anyio.fail_after(30):
            await stalling.stalled.wait()
        tasks.cancel_scope.cancel()

    async with live.session_factory() as session:
        saved = await session.get(TurnCheckpoint, question.id)
        answers = await session.scalars(
            select(Message).where(Message.conversation_id == question.conversation_id)
        )
        assert [m.role for m in answers] == [MessageRole.USER]  # not saved as interrupted
    assert saved is not None
    assert saved.state["toolbox"]["code_runs"] == ["total = 949278"]

    # Second attempt (another worker): rebuilds the session and carries on.
    executor = FakeExecutor(ExecutionResult(stdout=""), ExecutionResult(stdout="949278\n"))
    second = runner(
        live,
        ScriptedChatGenerator(
            [tool_call("run_python", code="print(total)"), answer("The total is 949,278.")]
        ),
        executor,
    )
    await second.handle(job)

    async with live.session_factory() as session:
        rows = list(
            await session.scalars(
                select(Message)
                .where(Message.conversation_id == question.conversation_id)
                .order_by(Message.position)
            )
        )
        leftover = await session.get(TurnCheckpoint, question.id)
    assert [code for code, _ in executor.calls] == ["total = 949278", "print(total)"]
    assert len(rows) == 2
    reply = rows[1]
    assert reply.content == "The total is 949,278."
    assert reply.error_message is None
    assert [call["arguments"]["code"] for call in reply.tool_calls or []] == [
        "total = 949278",
        "print(total)",
    ]
    assert leftover is None  # deleted with the answer's save
    notes = [
        item[1]["text"]
        async for item in live.events.read(str(question.id), block_s=5)
        if item is not None and item[0] == "note"
    ]
    assert RESUMED_NOTE in notes


async def test_questions_get_a_second_attempt_for_resuming(live: LiveApp) -> None:
    async with live.client(answered("Nothing to compute.")) as client:
        conversation_id = await new_conversation(client)
        await ask(client, conversation_id, "Anything?")
    async with live.session_factory() as session:
        job = await session.scalar(select(Job).where(Job.kind == TURN_JOB))
    assert job is not None
    assert job.max_attempts == live.settings.turn_attempts == 2

"""Checkpoints: an interrupted answer resumes from its last step on another attempt."""

import json
import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.checkpoint import Checkpoint
from app.agent.events import AgentEvent, AnswerResetEvent, NoteEvent, PlanEvent, ReviewEvent
from app.agent.prompts import RESUMED_NOTE
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError, Mode
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult
from tests.fakes import (
    FakeExecutor,
    FakeStorage,
    ScriptedChatGenerator,
    answer,
    make_dataset,
    tool_call,
)

pytestmark = pytest.mark.anyio

PLAN = "1. Check the data\n2. Compute the total"


class MemoryCheckpoints:
    """A checkpoint store that keeps what a database would: JSON."""

    def __init__(self, saved: dict[str, Any] | None = None) -> None:
        self.saved = saved
        self.stages: list[str] = []
        self.fail = False

    async def load(self) -> Checkpoint | None:
        return Checkpoint.from_json(self.saved) if self.saved else None

    async def save(self, checkpoint: Checkpoint) -> None:
        if self.fail:
            raise ConnectionError("database down")
        self.saved = json.loads(json.dumps(checkpoint.to_json()))
        self.stages.append(checkpoint.stage)


class Attempt:
    """One attempt at the answer, as one worker would make it."""

    def __init__(self, settings: Settings, replies: list[Any], *results: ExecutionResult) -> None:
        self.generator = ScriptedChatGenerator(replies)
        self.executor = FakeExecutor(*results)
        storage = FakeStorage()
        storage.objects["balance.parquet"] = b"PAR1"
        self.events: list[AgentEvent] = []
        self.service = AgentService(
            settings, cast(ChatGenerator, self.generator), self.executor, storage
        )

    async def ask(self, store: MemoryCheckpoints, mode: Mode = "quick") -> AgentOutcome:
        async def record(file: ArtifactFile) -> Artifact:
            return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

        async def emit(event: AgentEvent) -> None:
            self.events.append(event)

        return await self.service.answer(
            "What was net worth in 2007?",
            history=[],
            datasets=[make_dataset("Balance", "balance.parquet")],
            record_artifact=record,
            emit=emit,
            mode=mode,
            checkpoints=store,
        )


async def interrupted(settings: Settings, store: MemoryCheckpoints, mode: Mode = "quick") -> None:
    """A first attempt that cleans the data, then loses its model (a stand-in for a crash)."""
    replies: list[Any] = [answer(PLAN)] if mode == "deep" else []
    replies += [
        tool_call("run_python", code="clean = df_balance.dropna()"),
        RuntimeError("worker killed"),
    ]
    first = Attempt(settings, replies, ExecutionResult(stdout=""))
    with pytest.raises(AgentUnavailableError):
        await first.ask(store, mode)


async def test_a_checkpoint_is_saved_after_each_step(settings: Settings) -> None:
    store = MemoryCheckpoints()
    attempt = Attempt(
        settings,
        [
            tool_call("run_python", code="clean = df_balance.dropna()"),
            tool_call("run_python", code="print(clean.net_worth.sum())"),
            answer("Net worth was 949,278."),
        ],
        ExecutionResult(stdout=""),
        ExecutionResult(stdout="949278\n"),
    )

    await attempt.ask(store)

    assert store.stages == ["work", "work"]
    assert store.saved is not None
    saved = Checkpoint.from_json(store.saved)
    assert saved is not None
    assert saved.step_count == 2
    assert saved.toolbox["code_runs"] == [
        "clean = df_balance.dropna()",
        "print(clean.net_worth.sum())",
    ]
    assert saved.chat_messages[0].is_from("system")


async def test_an_interrupted_answer_resumes_from_its_last_step(settings: Settings) -> None:
    store = MemoryCheckpoints()
    await interrupted(settings, store)

    second = Attempt(
        settings,
        [
            tool_call("run_python", code="print(clean.net_worth.sum())"),
            answer("Net worth was 949,278."),
        ],
        ExecutionResult(stdout=""),  # the replay of the first attempt's code
        ExecutionResult(stdout="949278\n"),
    )
    outcome = await second.ask(store)

    assert outcome.answer == "Net worth was 949,278."
    assert outcome.verified
    # The session was rebuilt by replaying the code that had run, before going on.
    assert [code for code, _ in second.executor.calls] == [
        "clean = df_balance.dropna()",
        "print(clean.net_worth.sum())",
    ]
    # The model carried on from the saved conversation, not from the question again.
    first_call = second.generator.calls[0]
    results = [m.tool_call_result for m in first_call if m.tool_call_result]
    assert [r.origin.arguments["code"] for r in results] == ["clean = df_balance.dropna()"]
    # The answer keeps the whole trace and counts the first attempt's tokens too.
    assert [c["arguments"]["code"] for c in outcome.tool_calls] == [
        "clean = df_balance.dropna()",
        "print(clean.net_worth.sum())",
    ]
    assert outcome.prompt_tokens == 10 + 10 + 20
    assert second.events[:2] == [AnswerResetEvent(), NoteEvent(RESUMED_NOTE)]


async def test_a_resumed_deep_answer_keeps_its_plan(settings: Settings) -> None:
    store = MemoryCheckpoints()
    await interrupted(settings, store, mode="deep")

    second = Attempt(
        settings,
        [
            tool_call("run_python", code="print(clean.net_worth.sum())"),
            answer("Net worth was 949,278."),
            answer('{"ok": true, "issues": []}'),  # the review
        ],
        ExecutionResult(stdout=""),
        ExecutionResult(stdout="949278\n"),
    )
    outcome = await second.ask(store, mode="deep")

    assert not any(isinstance(e, PlanEvent) for e in second.events)  # shown the first time
    assert outcome.analysis is not None
    assert outcome.analysis["plan"] == ["Check the data", "Compute the total"]
    assert outcome.analysis["review"]["ok"] is True


async def test_an_answer_sent_back_is_not_sent_back_again(settings: Settings) -> None:
    store = MemoryCheckpoints()
    first = Attempt(
        settings,
        [
            tool_call("run_python", code="print(1)"),
            answer("Net worth was 949,278."),  # unsourced: sent back
            tool_call("run_python", code="print(949278)"),
            RuntimeError("worker killed"),
        ],
        ExecutionResult(stdout="1\n"),
        ExecutionResult(stdout="949278\n"),
    )
    with pytest.raises(AgentUnavailableError):
        await first.ask(store)
    assert store.stages[-1] == "verify"

    second = Attempt(
        settings,
        [answer("Net worth was 949,279.")],  # still unsourced, but it had its one send-back
        ExecutionResult(stdout=""),
        ExecutionResult(stdout=""),
    )
    outcome = await second.ask(store)

    assert outcome.answer == "Net worth was 949,279."
    assert outcome.reprompted
    assert len(second.generator.calls) == 1
    assert outcome.figures.unsupported == ["949279"]


async def test_a_revision_in_progress_is_not_reviewed_again(settings: Settings) -> None:
    store = MemoryCheckpoints()
    first = Attempt(
        settings,
        [
            answer(PLAN),
            tool_call("run_python", code="print(949278)"),
            answer("Net worth was 949,278."),
            answer('{"ok": false, "issues": ["Say which year"]}'),
            tool_call("run_python", code="print(2007)"),
            RuntimeError("worker killed"),
        ],
        ExecutionResult(stdout="949278\n"),
        ExecutionResult(stdout="2007\n"),
    )
    with pytest.raises(AgentUnavailableError):
        await first.ask(store, mode="deep")
    assert store.stages[-1] == "revise"

    second = Attempt(
        settings,
        [answer("Net worth was 949,278 in 2007.")],
        ExecutionResult(stdout=""),
        ExecutionResult(stdout=""),
    )
    outcome = await second.ask(store, mode="deep")

    assert outcome.answer == "Net worth was 949,278 in 2007."
    assert not any(isinstance(e, ReviewEvent) for e in second.events)
    assert outcome.analysis is not None
    assert outcome.analysis["review"]["issues"] == ["Say which year"]
    assert outcome.analysis["review"]["revised"] is True


async def test_the_model_is_told_when_the_session_could_not_be_rebuilt(
    settings: Settings,
) -> None:
    store = MemoryCheckpoints()
    await interrupted(settings, store)

    second = Attempt(
        settings,
        [tool_call("run_python", code="print(clean.shape)"), answer("It has 2 rows.")],
        ExecutionResult(stdout="", error="MemoryError"),  # the replay fails
        ExecutionResult(stdout="(2, 2)\n"),
    )
    await second.ask(store)

    tool_result = second.generator.calls[1][-1].tool_call_result
    assert tool_result is not None
    assert "could not be fully rebuilt" in str(tool_result.result)


async def test_a_checkpoint_from_another_version_starts_over(settings: Settings) -> None:
    store = MemoryCheckpoints()
    await interrupted(settings, store)
    assert store.saved is not None
    store.saved["version"] = 0

    second = Attempt(
        settings,
        [tool_call("run_python", code="print(949278)"), answer("Net worth was 949,278.")],
        ExecutionResult(stdout="949278\n"),
    )
    outcome = await second.ask(store)

    assert [code for code, _ in second.executor.calls] == ["print(949278)"]  # no replay
    assert len(outcome.tool_calls) == 1
    assert not any(isinstance(e, NoteEvent) for e in second.events)


async def test_a_failed_checkpoint_does_not_fail_the_answer(settings: Settings) -> None:
    store = MemoryCheckpoints()
    store.fail = True
    attempt = Attempt(
        settings,
        [tool_call("run_python", code="print(949278)"), answer("Net worth was 949,278.")],
        ExecutionResult(stdout="949278\n"),
    )

    outcome = await attempt.ask(store)

    assert outcome.answer == "Net worth was 949,278."


async def test_a_resumed_answer_keeps_its_step_limit(settings: Settings) -> None:
    limited = settings.model_copy(update={"agent_max_steps": 2})
    store = MemoryCheckpoints()
    await interrupted(limited, store)  # one step used

    second = Attempt(
        limited,
        [
            tool_call("run_python", code="print(1)"),  # the second and last step
            answer("So far: the data was cleaned and printed 1."),  # the partial write-up
        ],
        ExecutionResult(stdout=""),
        ExecutionResult(stdout="1\n"),
    )
    outcome = await second.ask(store)

    # One step was left: after it the limit was reached and what was done was written up.
    assert outcome.partial
    assert len(outcome.tool_calls) == 2
    assert outcome.answer == "So far: the data was cleaned and printed 1."


async def test_a_turn_interrupted_after_asking_does_not_ask_again(settings: Settings) -> None:
    store = MemoryCheckpoints()
    first = Attempt(
        settings,
        [tool_call("ask_user", question="Gross or net?", options=["Gross", "Net"])],
    )
    await first.ask(store)  # the worker stops before the answer is saved
    assert store.saved is not None

    second = Attempt(settings, [])  # a model call would fail the test
    outcome = await second.ask(store)

    assert outcome.answer == "Gross or net?"
    assert outcome.clarification == {"question": "Gross or net?", "options": ["Gross", "Net"]}

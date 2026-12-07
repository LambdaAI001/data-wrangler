"""AgentService with a scripted LLM, a fake executor and in-memory storage."""

import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat import FallbackChatGenerator
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.events import AgentEvent, ArtifactEvent, ToolCallEvent, ToolResultEvent
from app.agent.history import HistoryMessage
from app.agent.prompts import MAX_STEPS_ANSWER, VERIFY_PROMPT
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError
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

WORKSPACE_ID = uuid.uuid4()


class Run:
    """One agent turn with everything observable."""

    def __init__(self, settings: Settings, replies: list[Any], *results: ExecutionResult) -> None:
        self.generator = ScriptedChatGenerator(replies)
        self.executor = FakeExecutor(*results)
        self.storage = FakeStorage()
        self.storage.objects["balance.parquet"] = b"PAR1"
        self.storage.objects["other.parquet"] = b"PAR1"
        self.events: list[AgentEvent] = []
        self.recorded: list[ArtifactFile] = []
        self.service = AgentService(
            settings, cast(ChatGenerator, self.generator), self.executor, self.storage
        )

    async def _record(self, file: ArtifactFile) -> Artifact:
        self.recorded.append(file)
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def _emit(self, event: AgentEvent) -> None:
        self.events.append(event)

    async def ask(
        self,
        question: str = "What was net worth in 2007?",
        history: list[HistoryMessage] | None = None,
    ) -> AgentOutcome:
        datasets = [
            make_dataset("Balance", "balance.parquet"),
            make_dataset("Other", "other.parquet"),
        ]
        return await self.service.answer(
            question,
            history=history or [],
            datasets=datasets,
            record_artifact=self._record,
            emit=self._emit,
        )


async def test_full_turn_emits_events_and_records_trace(settings: Settings) -> None:
    chart = ArtifactFile("chart_1.png", "image/png", b"\x89PNG")
    run = Run(
        settings,
        [
            tool_call("list_datasets"),
            tool_call("describe_dataset", dataset="df_balance"),
            tool_call("run_python", code="print(df_balance.shape)"),
            answer("Net worth was **NZ$949,278m**.", model="mistralai/mistral-large-4-1t-a52b"),
        ],
        ExecutionResult(stdout="(2, 1)\n", artifacts=[chart]),
    )

    outcome = await run.ask()

    assert outcome.answer == "Net worth was **NZ$949,278m**."
    assert outcome.model == "mistralai/mistral-large-4-1t-a52b"
    assert outcome.verified
    assert not outcome.reprompted
    assert (outcome.prompt_tokens, outcome.completion_tokens) == (50, 22)
    assert [entry["tool"] for entry in outcome.tool_calls] == [
        "list_datasets",
        "describe_dataset",
        "run_python",
    ]
    assert [type(e).__name__ for e in run.events] == [
        "ToolCallEvent",
        "ToolResultEvent",
        "ToolCallEvent",
        "ToolResultEvent",
        "ToolCallEvent",
        "ArtifactEvent",
        "ToolResultEvent",
    ]
    code_call = run.events[4]
    assert isinstance(code_call, ToolCallEvent)
    assert code_call.arguments == {"code": "print(df_balance.shape)"}
    assert isinstance(run.events[5], ArtifactEvent)
    assert run.events[5].call_id == code_call.call_id
    assert outcome.artifact_ids == [run.events[5].artifact_id]
    assert run.recorded == [chart]

    # Only the dataset the code referenced was downloaded and passed to the executor.
    [(_, paths)] = run.executor.calls
    assert list(paths) == ["df_balance"]


async def test_describe_dataset_returns_profile_including_codes(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("describe_dataset", dataset="Balance"),
            tool_call("run_python", code="1"),
            answer("ok"),
        ],
    )

    outcome = await run.ask()

    assert '".."' in outcome.tool_calls[0]["output"]
    assert '"variable": "df_balance"' in outcome.tool_calls[0]["output"]


async def test_unknown_dataset_is_reported_to_the_model(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("describe_dataset", dataset="df_missing"),
            tool_call("run_python", code="1"),
            answer("ok"),
        ],
    )

    outcome = await run.ask()

    first = outcome.tool_calls[0]
    assert first["is_error"]
    assert "Available variables: df_balance, df_other" in first["output"]


async def test_failing_code_is_returned_so_the_model_can_fix_it(settings: Settings) -> None:
    run = Run(
        settings,
        [
            tool_call("run_python", code="df_balance['missing']"),
            tool_call("run_python", code="print(df_balance.columns)"),
            answer("fixed"),
        ],
        ExecutionResult(stdout="", error="KeyError: 'missing'"),
        ExecutionResult(stdout="Index(['net_worth'])"),
    )

    outcome = await run.ask()

    failed, succeeded = outcome.tool_calls
    assert failed["is_error"]
    assert "KeyError: 'missing'" in failed["output"]
    assert not succeeded["is_error"]
    result_events = [e for e in run.events if isinstance(e, ToolResultEvent)]
    assert [e.is_error for e in result_events] == [True, False]
    # The model saw the error text in the tool message before retrying.
    tool_result = run.generator.calls[1][-1].tool_call_result
    assert tool_result is not None
    assert "KeyError" in tool_result.result
    assert outcome.verified


async def test_answer_without_code_is_sent_back_for_verification(settings: Settings) -> None:
    run = Run(
        settings,
        [
            answer("Net worth was about 900 billion."),
            tool_call("run_python", code="print(df_balance)"),
            answer("Verified: NZ$949,278m."),
        ],
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.reprompted
    assert outcome.verified
    assert outcome.answer == "Verified: NZ$949,278m."
    second_run_messages = run.generator.calls[1]
    assert second_run_messages[-1].text == VERIFY_PROMPT
    assert second_run_messages[-2].text == "Net worth was about 900 billion."
    assert sum(1 for m in second_run_messages if m.is_from("system")) == 1


async def test_answer_after_only_failed_code_is_sent_back(settings: Settings) -> None:
    # Code that failed verified nothing: figures in the answer still need checking.
    run = Run(
        settings,
        [
            tool_call("run_python", code="df_balance['missing']"),
            answer("Net worth was about 900 billion."),
            tool_call("run_python", code="print(df_balance)"),
            answer("Verified: NZ$949,278m."),
        ],
        ExecutionResult(stdout="", error="KeyError: 'missing'"),
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.reprompted
    assert outcome.verified
    assert outcome.answer == "Verified: NZ$949,278m."
    assert run.generator.calls[2][-1].text == VERIFY_PROMPT


async def test_verification_reprompt_happens_only_once(settings: Settings) -> None:
    run = Run(settings, [answer("Total sales were 48,210."), answer("Total sales were 48,210.")])

    outcome = await run.ask("What were total sales?")

    assert len(run.generator.calls) == 2
    assert outcome.reprompted
    assert not outcome.verified
    assert outcome.answer == "Total sales were 48,210."


async def test_history_is_sent_to_the_model(settings: Settings) -> None:
    run = Run(settings, [tool_call("run_python", code="1"), answer("ok")])
    history = [
        HistoryMessage("user", "old question"),
        HistoryMessage("assistant", "old answer"),
    ]

    await run.ask("new question", history=history)

    texts = [m.text for m in run.generator.calls[0] if not m.is_from("system")]
    assert texts == ["old question", "old answer", "new question"]


async def test_history_window_keeps_only_recent_messages(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_history_messages": 1})
    run = Run(settings, [tool_call("run_python", code="1"), answer("ok")])
    history = [HistoryMessage("user", "older"), HistoryMessage("assistant", "newer")]

    await run.ask("now", history=history)

    texts = [m.text for m in run.generator.calls[0] if not m.is_from("system")]
    assert texts == ["newer", "now"]


async def test_step_limit_writes_up_what_was_established(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_max_steps": 2})
    run = Run(
        settings,
        [
            tool_call("run_python", code="print(df_balance.shape)"),
            tool_call("run_python", code="print(df_balance.net_worth.sum())"),
            answer("I did not finish. So far: net worth totals 949,278."),
        ],
        ExecutionResult(stdout="(10, 3)"),
        ExecutionResult(stdout="949278"),
    )

    outcome = await run.ask()

    assert outcome.answer == "I did not finish. So far: net worth totals 949,278."
    assert outcome.verified
    assert not outcome.reprompted
    system, user = run.generator.calls[-1]  # one tool-free call: no conversation replayed
    assert "step limit" in (system.text or "")
    assert "print(df_balance.net_worth.sum())" in (user.text or "")
    assert "949278" in (user.text or "")
    assert outcome.prompt_tokens == 10 + 10 + 20  # the write-up is counted


async def test_step_limit_with_nothing_established_gives_the_generic_answer(
    settings: Settings,
) -> None:
    settings = settings.model_copy(update={"agent_max_steps": 2})
    run = Run(
        settings,
        [tool_call("run_python", code="1/0"), tool_call("run_python", code="2/0")],
        ExecutionResult(stdout="", error="ZeroDivisionError"),
        ExecutionResult(stdout="", error="ZeroDivisionError"),
    )

    outcome = await run.ask()

    assert outcome.answer == MAX_STEPS_ANSWER
    assert len(run.generator.calls) == 2  # no write-up call


async def test_step_limit_write_up_failure_gives_the_generic_answer(settings: Settings) -> None:
    settings = settings.model_copy(update={"agent_max_steps": 2})
    run = Run(
        settings,
        [
            tool_call("run_python", code="1"),
            tool_call("run_python", code="2"),
            RuntimeError("provider down"),
        ],
    )

    outcome = await run.ask()

    assert outcome.answer == MAX_STEPS_ANSWER


async def test_provider_failure_becomes_llm_unavailable(settings: Settings) -> None:
    run = Run(settings, [ConnectionError("nvidia is down")])

    with pytest.raises(AgentUnavailableError) as caught:
        await run.ask()

    assert "nvidia" not in caught.value.message


async def test_fallback_model_answers_when_primary_fails(settings: Settings) -> None:
    primary = ScriptedChatGenerator([RuntimeError("429 Too Many Requests")])
    fallback = ScriptedChatGenerator(
        [tool_call("run_python", model="fallback-model", code="1"), answer("ok", "fallback-model")]
    )
    # After a failure the primary is tried again first on every step; script that too.
    primary._replies.append(RuntimeError("429 Too Many Requests"))
    generator = FallbackChatGenerator(chat_generators=[primary, fallback])
    service = AgentService(settings, generator, FakeExecutor(), FakeStorage())

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError("no artifacts expected")

    async def emit(_: AgentEvent) -> None:
        return None

    outcome = await service.answer("q", history=[], datasets=[], record_artifact=record, emit=emit)

    assert outcome.model == "fallback-model"
    assert outcome.answer == "ok"


async def test_no_generator_configured(settings: Settings) -> None:
    service = AgentService(settings, None, FakeExecutor(), FakeStorage())

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError

    async def emit(_: AgentEvent) -> None:
        return None

    with pytest.raises(AgentUnavailableError):
        await service.answer("q", history=[], datasets=[], record_artifact=record, emit=emit)

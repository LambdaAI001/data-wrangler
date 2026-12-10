"""Deep analysis: plan, work, review, revise once (scripted model, fake executor)."""

import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.deep import _trace, parse_plan, parse_review, with_plan
from app.agent.events import AgentEvent, PlanEvent, ReviewEvent
from app.agent.llm.adapter import CACHE_KEY, cache_key
from app.agent.service import AgentOutcome, AgentService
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

PLAN = "1. Check for duplicate ids\n2. Fit a regression with region controls\n3. Report a CI"


def test_plans_are_numbered_steps() -> None:
    assert parse_plan(f"Here is the plan:\n{PLAN}\n") == [
        "Check for duplicate ids",
        "Fit a regression with region controls",
        "Report a CI",
    ]
    assert parse_plan("no steps here") == []


def test_reviews_are_read_leniently() -> None:
    assert parse_review('{"ok": true, "issues": []}') == (True, [])
    assert parse_review('Result:\n{"ok": false, "issues": ["No CI given"]}') == (
        False,
        ["No CI given"],
    )
    assert parse_review('{"issues": ["x", "", "y"]}') == (False, ["x", "y"])
    assert parse_review("not json at all") == (True, [])  # the draft stands


def _run(call_id: str, code: str, output: str) -> dict[str, object]:
    return {"call_id": call_id, "tool": "run_python", "arguments": {"code": code}, "output": output}


def test_reviewer_sees_the_full_output_with_its_end() -> None:
    # The stored trace keeps only the start of an output; the result is printed last.
    full = "row\n" * 2_000 + "coef = 2.58"
    shown = _trace([_run("a", "fit()", full[:4_000])], {"a": full})
    assert shown.rstrip().endswith("coef = 2.58")
    assert "characters cut" in shown


def test_reviewer_trace_keeps_the_newest_runs_within_its_budget() -> None:
    runs = [_run(str(i), f"step_{i}()", "x" * 4_000) for i in range(20)]
    shown = _trace(runs, {})
    assert "step_19()" in shown
    assert "step_0()" not in shown
    assert shown.startswith("[")  # the note on runs not shown comes first
    assert "earlier runs not shown" in shown
    assert shown.index("step_18()") < shown.index("step_19()")  # oldest first


def test_the_agent_receives_the_plan_with_the_question() -> None:
    assert with_plan("Why?", []) == "Why?"
    asked = with_plan("Why?", ["Check data", "Fit model"])
    assert asked.startswith("Why?\n\nWork through this analysis plan")
    assert "1. Check data\n2. Fit model" in asked


class DeepRun:
    def __init__(
        self, settings: Settings, replies: list[Any], reviews: list[Any] | None = None
    ) -> None:
        self.generator = ScriptedChatGenerator(replies)
        self.reviewer = ScriptedChatGenerator(reviews) if reviews is not None else None
        storage = FakeStorage()
        storage.objects["balance.parquet"] = b"PAR1"
        self.events: list[AgentEvent] = []
        self.service = AgentService(
            settings,
            cast(ChatGenerator, self.generator),
            FakeExecutor(
                ExecutionResult(stdout="2.58\n"), ExecutionResult(stdout="2.58 [2.45, 2.70]\n")
            ),
            storage,
            review_generator=cast(ChatGenerator, self.reviewer) if self.reviewer else None,
        )

    async def ask(self, cache_scope: str | None = None) -> AgentOutcome:
        async def record(file: ArtifactFile) -> Artifact:
            return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

        async def emit(event: AgentEvent) -> None:
            self.events.append(event)

        return await self.service.answer(
            "What is the effect of spend on sales?",
            history=[],
            datasets=[make_dataset("Balance", "balance.parquet")],
            record_artifact=record,
            emit=emit,
            mode="deep",
            cache_scope=cache_scope,
        )


async def test_deep_turn_plans_reviews_and_revises(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),  # planner
            tool_call("run_python", code="print(2.58)"),
            answer("Each 1,000 of spend adds 2.58."),  # draft
            answer('{"ok": false, "issues": ["Give a confidence interval"]}'),  # reviewer
            tool_call("run_python", code="print(ci)"),  # revision
            answer("Each 1,000 of spend adds 2.58 (95% CI 2.45 to 2.70)."),
        ],
    )

    outcome = await run.ask()

    assert outcome.answer == "Each 1,000 of spend adds 2.58 (95% CI 2.45 to 2.70)."
    assert outcome.analysis == {
        "mode": "deep",
        "plan": ["Check for duplicate ids", "Fit a regression with region controls", "Report a CI"],
        "review": {
            "ok": False,
            "issues": ["Give a confidence interval"],
            "revised": True,
            "findings": [],
            "reviewer": "test-model",
        },
    }
    plans = [e for e in run.events if isinstance(e, PlanEvent)]
    reviews = [e for e in run.events if isinstance(e, ReviewEvent)]
    assert len(plans) == 1
    assert reviews == [ReviewEvent(ok=False, issues=["Give a confidence interval"], revised=True)]
    agent_question = run.generator.calls[1][-1].text or ""
    assert "Work through this analysis plan" in agent_question
    # Planner and reviewer tokens count too: 6 calls in all.
    assert len(run.generator.calls) == 6
    assert outcome.prompt_tokens == 20 + 10 + 20 + 20 + 10 + 20


async def test_a_sound_draft_is_kept(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),
            tool_call("run_python", code="print(2.58)"),
            answer("Each 1,000 of spend adds 2.58."),
            answer('{"ok": true, "issues": []}'),
        ],
    )

    outcome = await run.ask()

    assert outcome.analysis is not None
    assert outcome.analysis["review"] == {
        "ok": True,
        "issues": [],
        "revised": False,
        "findings": [],
        "reviewer": "test-model",
    }
    assert len(run.generator.calls) == 4


async def test_only_agent_steps_ask_the_provider_to_cache(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),  # planner: one-off
            tool_call("run_python", code="print(2.58)"),  # agent steps: cached
            answer("Each 1,000 of spend adds 2.58."),
            answer('{"ok": true, "issues": []}'),  # reviewer: one-off
        ],
    )

    await run.ask(cache_scope="conversation-1")

    marked = [CACHE_KEY in (kwargs or {}) for kwargs in run.generator.generation_kwargs]
    assert marked == [False, True, True, False]
    keys = {(kwargs or {}).get(CACHE_KEY) for kwargs in run.generator.generation_kwargs[1:3]}
    assert keys == {cache_key("conversation-1")}


async def test_a_separate_reviewer_reviews_the_draft(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),
            tool_call("run_python", code="print(2.58)"),
            answer("Each 1,000 of spend adds 2.58."),
        ],
        reviews=[answer('{"ok": true, "issues": []}', model="other-family-model")],
    )

    outcome = await run.ask()

    assert run.reviewer is not None
    assert len(run.reviewer.calls) == 1
    assert "Draft answer:\nEach 1,000 of spend adds 2.58." in (run.reviewer.calls[0][-1].text or "")
    assert len(run.generator.calls) == 3  # planner and agent only
    assert outcome.analysis is not None
    assert outcome.analysis["review"]["reviewer"] == "other-family-model"


async def test_the_reviewer_is_told_what_the_figure_check_found(settings: Settings) -> None:
    run = DeepRun(
        settings.model_copy(update={"agent_figure_check": "record"}),  # no send-back first
        [
            answer(PLAN),
            tool_call("run_python", code="print(2.58)"),
            answer("Each 1,000 of spend adds 2.58, about 4.75% of sales."),
            answer('{"ok": true, "issues": []}'),
        ],
    )

    outcome = await run.ask()

    review_prompt = run.generator.calls[3][-1].text or ""
    assert "Automated checks:\n- These figures in the draft appear in no code output: 4.75" in (
        review_prompt
    )
    assert outcome.analysis is not None
    assert outcome.analysis["review"]["findings"] == [
        "These figures in the draft appear in no code output: 4.75."
    ]


async def test_without_findings_the_reviewer_is_told_so(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),
            tool_call("run_python", code="print(2.58)"),
            answer("Each 1,000 of spend adds 2.58."),
            answer('{"ok": true, "issues": []}'),
        ],
    )

    await run.ask()

    assert "Automated checks:\n(none found)" in (run.generator.calls[3][-1].text or "")


async def test_a_deep_question_back_to_the_user_is_not_reviewed(settings: Settings) -> None:
    run = DeepRun(
        settings,
        [
            answer(PLAN),
            tool_call("ask_user", question="Which spend?", options=["Online", "TV"]),
        ],
    )

    outcome = await run.ask()

    assert outcome.answer == "Which spend?"
    assert len(run.generator.calls) == 2  # no review call
    assert not any(isinstance(e, ReviewEvent) for e in run.events)

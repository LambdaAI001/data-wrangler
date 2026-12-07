"""The data analysis agent: a Haystack Agent with dataset tools and a verification net."""

import functools
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import anyio
import structlog
from haystack.components.agents import Agent
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage, ChatRole

from app.agent.datasets import DatasetFiles, ParquetSource, RunLocalFiles, assign_variables
from app.agent.deep import REVISE_PROMPT, DeepAnalysis, Plan, with_plan
from app.agent.earlier_work import earlier_work_context, with_earlier_work
from app.agent.events import EmitEvent, PlanEvent, PrivacyEvent, ReviewEvent
from app.agent.figures import figures_outside_code, unverified_figures
from app.agent.glossary import GlossaryEntry, glossary_context, with_glossary
from app.agent.history import HistoryMessage, earlier_answers, history_messages
from app.agent.prompts import MAX_STEPS_ANSWER, SYSTEM_PROMPT, VERIFY_PROMPT
from app.agent.streaming import AnswerStream
from app.agent.tools import AgentToolbox, RecordArtifact
from app.agent.usage import TokenUsage
from app.agent.wrap_up import write_up_partial
from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.db.models import Dataset
from app.executor import CodeExecutor
from app.infra.storage import ObjectStore
from app.privacy.detector import PiiDetector
from app.privacy.guard import PrivacyError, privacy_error_in
from app.privacy.session import PrivacySession

logger = structlog.get_logger(__name__)

_MAX_STEPS = "max_agent_steps"

Mode = Literal["quick", "deep"]


class AgentUnavailableError(ServiceUnavailableError):
    code = "llm_unavailable"


@dataclass(slots=True)
class AgentOutcome:
    answer: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    artifact_ids: list[uuid.UUID] = field(default_factory=list)
    verified: bool = False
    """True when at least one run_python call succeeded during this turn."""
    reprompted: bool = False
    partial: bool = False
    """The step limit was reached; the answer writes up what was established so far."""
    figures_outside_code: int = 0
    """How many figures in an answer that ran code appear in none of its code or output."""
    privacy: PrivacySession | None = None
    """The answer's privacy session (masking summary; reused to mask follow-ups)."""
    analysis: dict[str, Any] | None = None
    """Deep analysis only: ``{"mode": "deep", "plan": [...], "review": {...}}``."""


class AgentService:
    def __init__(
        self,
        settings: Settings,
        generator: ChatGenerator | None,
        executor: CodeExecutor,
        storage: ObjectStore,
        parquet: ParquetSource | None = None,
        detector: PiiDetector | None = None,
        deep_generator: ChatGenerator | None = None,
    ) -> None:
        """``parquet`` is a shared cache (workers); without one each run downloads afresh."""
        self._settings = settings
        self._generator = generator
        self._executor = executor
        self._storage = storage
        self._parquet = parquet
        self._detector = detector
        self._deep_generator = deep_generator

    @property
    def available(self) -> bool:
        return self._generator is not None

    async def answer(
        self,
        question: str,
        *,
        history: Sequence[HistoryMessage],
        datasets: Sequence[Dataset],
        record_artifact: RecordArtifact,
        emit: EmitEvent,
        mode: Mode = "quick",
        glossary: Sequence[GlossaryEntry] = (),
    ) -> AgentOutcome:
        """Answer ``question``, emitting tool events and the draft answer text as they happen.

        Safety net: if the model answers without any successful code run (none ran, or all
        failed) and the answer states a figure that was not already in front of it (question,
        conversation, notes on earlier work), it is asked once to verify the answer with
        run_python. Replies that need no data ("thanks", rewording an earlier answer) are
        accepted as they are.

        Deep mode plans first, gets more steps, and has the draft reviewed (and revised once
        when the review finds issues) before answering; see app.agent.deep.
        """
        if self._generator is None:
            raise AgentUnavailableError("The language model is not configured.")
        started = time.perf_counter()
        stream = AnswerStream(emit)

        async with _temporary_directory() as workdir:
            views = assign_variables(datasets, self._settings.executor_eager_load_max_bytes)
            source = self._parquet or RunLocalFiles(self._storage, workdir)
            privacy = await self._privacy(views, source, emit)
            toolbox = AgentToolbox(
                views,
                DatasetFiles(source),
                self._executor,
                record_artifact,
                stream.emit,
                self._settings,
            )
            deep = mode == "deep"
            model = (self._deep_generator if deep else None) or self._generator
            generator = privacy.guard(model) if privacy else model
            # The question as the model sees it: with the workspace's definitions.
            context = glossary_context(glossary, question, self._settings.agent_glossary_max_chars)
            work = earlier_work_context(
                earlier_answers(history),
                self._settings.agent_earlier_work_answers,
                self._settings.agent_earlier_work_max_chars,
            )
            defined = with_earlier_work(with_glossary(question, context), work)
            recent = history_messages(history, self._settings.agent_history_messages)
            planner = DeepAnalysis(generator) if deep else None
            plan = await planner.plan(defined, views) if planner else Plan()
            if plan.steps:
                await stream.emit(PlanEvent(steps=plan.steps))
            agent = Agent(
                chat_generator=generator,
                tools=toolbox.tools(),
                system_prompt=SYSTEM_PROMPT,
                max_agent_steps=(
                    self._settings.agent_deep_max_steps if deep else self._settings.agent_max_steps
                ),
            )
            asked = with_plan(defined, plan.steps) if deep else defined
            messages = [*recent, ChatMessage.from_user(asked)]
            result = await self._run(agent, messages, stream)
            usage = TokenUsage.of_agent_result(result)
            reprompted = False

            unchecked = (
                unverified_figures(
                    (result["last_message"].text or ""), [asked, *(m.text or "" for m in recent)]
                )
                if toolbox.successful_code_runs == 0 and result.get("exit_reason") != _MAX_STEPS
                else []
            )
            if unchecked:
                reprompted = True
                logger.info("agent_reprompted_to_verify", figures=len(unchecked))
                # The unverified answer was streamed as a draft; it will be replaced.
                await stream.reset()
                follow_up = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)]
                result = await self._run(
                    agent, [*follow_up, ChatMessage.from_user(VERIFY_PROMPT)], stream
                )
                usage = usage + TokenUsage.of_agent_result(result)
            analysis: dict[str, Any] | None = None
            if planner is not None:
                result, analysis, extra = await self._review(
                    planner, plan, defined, toolbox, result, agent, stream
                )
                usage = usage + plan.usage + extra
            partial = None
            if result.get("exit_reason") == _MAX_STEPS:
                partial = await write_up_partial(
                    generator, defined, toolbox.trace, stream, self._generation_kwargs()
                )
                usage = usage + (partial[1] if partial else TokenUsage())
            if privacy is not None:
                await privacy.annotate(toolbox.trace, question)

        last: ChatMessage = result["last_message"]
        if partial is not None:
            answer = partial[0]  # what the analysis established before the step limit
        elif result.get("exit_reason") == _MAX_STEPS:
            answer = MAX_STEPS_ANSWER
            await stream.reset()
        else:
            answer = (last.text or "").strip()
        outside = (
            figures_outside_code(
                answer,
                toolbox.trace,
                toolbox.outputs.values(),
                [asked, *(m.text or "" for m in recent)],
            )
            if toolbox.successful_code_runs
            else []
        )
        outcome = AgentOutcome(
            answer=answer,
            model=str(last.meta.get("model") or self._settings.llm_model),
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            latency_ms=int((time.perf_counter() - started) * 1000),
            tool_calls=toolbox.trace,
            artifact_ids=toolbox.artifact_ids,
            verified=toolbox.successful_code_runs > 0,
            reprompted=reprompted,
            partial=partial is not None,
            figures_outside_code=len(outside),
            privacy=privacy,
            analysis=analysis,
        )
        logger.info(
            "agent_answered",
            model=outcome.model,
            tool_calls=len(outcome.tool_calls),
            verified=outcome.verified,
            reprompted=reprompted,
            figures_outside_code=outcome.figures_outside_code,
            exit_reason=result.get("exit_reason"),
            latency_ms=outcome.latency_ms,
        )
        return outcome

    async def _review(
        self,
        planner: DeepAnalysis,
        plan: Plan,
        question: str,
        toolbox: AgentToolbox,
        result: dict[str, Any],
        agent: Agent,
        stream: AnswerStream,
    ) -> tuple[dict[str, Any], dict[str, Any], TokenUsage]:
        """Review the draft; revise once if the reviewer found issues."""
        if result.get("exit_reason") == _MAX_STEPS:
            return result, {"mode": "deep", "plan": plan.steps, "review": None}, TokenUsage()
        draft = (result["last_message"].text or "").strip()
        review = await planner.review(question, plan.steps, toolbox.trace, draft, toolbox.outputs)
        usage = review.usage
        revised = bool(review.issues)
        # Before the revision streams, so the user sees why the draft is being replaced.
        await stream.emit(ReviewEvent(ok=review.ok, issues=review.issues, revised=revised))
        if revised:
            logger.info("deep_answer_revised", issues=len(review.issues))
            await stream.reset()
            follow_up = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)]
            issues = "\n".join(f"- {issue}" for issue in review.issues)
            prompt = ChatMessage.from_user(REVISE_PROMPT.format(issues=issues))
            result = await self._run(agent, [*follow_up, prompt], stream)
            usage = usage + TokenUsage.of_agent_result(result)
        record = {"ok": review.ok, "issues": review.issues, "revised": revised}
        return result, {"mode": "deep", "plan": plan.steps, "review": record}, usage

    async def _privacy(
        self, views: Sequence[Any], source: ParquetSource, emit: EmitEvent
    ) -> PrivacySession | None:
        """The answer's privacy session; fails closed when protection is unavailable.

        Progress goes straight to ``emit``: unlike tool events, it must not close the
        answer draft that may be streaming.
        """
        if not self._settings.privacy_enabled:
            return None
        if self._detector is None:
            raise PrivacyError("Personal data protection is unavailable, so Bella cannot answer.")

        async def report(counts: dict[str, int]) -> None:
            await emit(PrivacyEvent(counts=counts))

        session = PrivacySession(self._detector, report)
        await session.prepare(views, source)
        return session

    async def _run(
        self, agent: Agent, messages: list[ChatMessage], stream: AnswerStream
    ) -> dict[str, Any]:
        try:
            result = await agent.run_async(
                messages=messages,
                streaming_callback=stream.on_chunk,
                generation_kwargs=self._generation_kwargs(),
            )
        except Exception as exc:
            if (privacy_failure := privacy_error_in(exc)) is not None:
                logger.error("agent_privacy_failed", error_type=type(exc.__cause__).__name__)
                raise privacy_failure from exc
            # Provider failures (after retries and fallback) surface here. Details stay in
            # the logs; the client gets a stable, generic error.
            logger.exception("agent_llm_failed", error_type=type(exc).__name__)
            raise AgentUnavailableError(
                "The language model is unavailable. Please try again shortly."
            ) from exc
        await stream.flush()
        return result

    def _generation_kwargs(self) -> dict[str, Any]:
        return {
            "temperature": self._settings.llm_temperature,
            "max_tokens": self._settings.llm_max_tokens,
        }


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    path = Path(
        await anyio.to_thread.run_sync(functools.partial(tempfile.mkdtemp, prefix="bella-agent-"))
    )
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

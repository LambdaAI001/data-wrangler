"""The data analysis agent: a Haystack Agent with dataset tools and a verification net."""

import functools
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, cast

import anyio
import structlog
from haystack.components.agents import Agent
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage, ChatRole
from haystack.hooks import Hook, HookPoint

from app.agent.budget import ContextBudget
from app.agent.checkpoint import (
    Checkpoint,
    CheckpointStore,
    Progress,
    RestoreOnce,
    SaveAfterEachStep,
)
from app.agent.datasets import DatasetFiles, ParquetSource, RunLocalFiles, assign_variables
from app.agent.deep import REVISE_PROMPT, DeepAnalysis, Plan, with_plan
from app.agent.earlier_work import earlier_work_context, with_earlier_work
from app.agent.events import (
    AnswerResetEvent,
    EmitEvent,
    NoteEvent,
    PlanEvent,
    PrivacyEvent,
    ReviewEvent,
)
from app.agent.figures import FigureCheck, check_figures, tool_texts
from app.agent.glossary import GlossaryEntry, glossary_context, with_glossary
from app.agent.history import HistoryMessage, earlier_answers, history_messages
from app.agent.llm.adapter import CACHE_KEY, cache_key
from app.agent.prompts import (
    CUT_OFF_NOTE,
    CUT_OFF_PROMPT,
    MAX_STEPS_ANSWER,
    RESUMED_NOTE,
    SYSTEM_PROMPT,
    UNSUPPORTED_FIGURES_PROMPT,
    VERIFY_PROMPT,
)
from app.agent.streaming import AnswerStream
from app.agent.tools import ASK_USER, AgentToolbox, RecordArtifact, SaveTable
from app.agent.usage import TokenUsage, add_usage
from app.agent.wrap_up import write_up_partial
from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.db.models import Dataset, SavedTable
from app.executor import CodeExecutor, ExecutionSession, TableFile, stateless_session
from app.infra.storage import ObjectStore
from app.privacy.detector import PiiDetector
from app.privacy.guard import PrivacyError, privacy_error_in
from app.privacy.session import PrivacySession

logger = structlog.get_logger(__name__)

_MAX_STEPS = "max_agent_steps"
_CUT_OFF = "length"
"""The Agent's exit reason when the model's last reply hit the output limit."""
_CUT_OFF_MAX_TOKENS = 32_768
"""The most output a cut-off answer is given when asked again (twice the setting)."""

KeepTable = Callable[[TableFile, frozenset[uuid.UUID], Mapping[str, str]], Awaitable[SavedTable]]
"""Stores a table the code saved: given the datasets it came from and the values of their
personal-data columns (value -> entity type). Raises TableNotSavedError when refused."""

Mode = Literal["quick", "deep"]


class AgentUnavailableError(ServiceUnavailableError):
    code = "llm_unavailable"


@dataclass(slots=True)
class AgentOutcome:
    answer: str
    model: str
    usage: TokenUsage = field(default_factory=TokenUsage)
    latency_ms: int = 0
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    artifact_ids: list[uuid.UUID] = field(default_factory=list)
    verified: bool = False
    """True when at least one run_python call succeeded during this turn."""
    reprompted: bool = False
    partial: bool = False
    """The step limit was reached; the answer writes up what was established so far."""
    figures: FigureCheck = field(default_factory=FigureCheck)
    """Where each figure in the final answer came from, and those found nowhere."""
    privacy: PrivacySession | None = None
    """The answer's privacy session (masking summary; reused to mask follow-ups)."""
    analysis: dict[str, Any] | None = None
    """Deep analysis only: ``{"mode": "deep", "plan": [...], "review": {...}}``."""
    clarification: dict[str, Any] | None = None
    """When the model asked instead of answering: ``{"question", "options"}``; the
    question is the answer."""

    @property
    def prompt_tokens(self) -> int:
        return self.usage.prompt_tokens

    @property
    def completion_tokens(self) -> int:
        return self.usage.completion_tokens

    @property
    def figures_outside_code(self) -> int:
        """Figures in the final answer found in no output, question or conversation."""
        return len(self.figures.unsupported)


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
        review_generator: ChatGenerator | None = None,
    ) -> None:
        """``parquet`` is a shared cache (workers); without one each run downloads afresh."""
        self._settings = settings
        self._generator = generator
        self._executor = executor
        self._storage = storage
        self._parquet = parquet
        self._detector = detector
        self._deep_generator = deep_generator
        self._review_generator = review_generator

    @property
    def available(self) -> bool:
        return self._generator is not None

    def _within_budget(self, generator: ChatGenerator) -> ChatGenerator:
        """The agent's generator, keeping a long answer's prompt within budget."""
        high = self._settings.agent_context_high_tokens
        if not high:
            return generator
        budget = ContextBudget(
            generator, high_tokens=high, low_tokens=self._settings.agent_context_low_tokens
        )
        return cast(ChatGenerator, budget)

    def _session(self) -> AbstractAsyncContextManager[ExecutionSession]:
        """One Python session for the answer's runs, so variables carry from run to run."""
        if self._settings.executor_sessions:
            return self._executor.session()
        return stateless_session(self._executor)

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
        cache_scope: str | None = None,
        checkpoints: CheckpointStore | None = None,
        saved_tables: Sequence[SavedTable] = (),
        saved_sources: Mapping[uuid.UUID, frozenset[uuid.UUID]] | None = None,
        keep_table: KeepTable | None = None,
        min_group_size: int = 0,
    ) -> AgentOutcome:
        """Answer ``question``, emitting tool events and the draft answer text as they happen.

        Safety net ("no number without code"): every figure in the answer must appear in the
        output of a tool call in this answer, or in the question, the conversation or the
        notes on earlier work (rounded, scaled or as a percentage counts; see
        app.agent.figures). Otherwise the model is sent back once to compute the figures it
        could not source. Replies that need no data ("thanks", rewording an earlier answer)
        state no new figures and pass as they are.

        Deep mode plans first, gets more steps, and has the draft reviewed (and revised once
        when the review finds issues) before answering; see app.agent.deep.

        ``cache_scope`` (the conversation id) lets the provider cache the prompt prefix the
        agent's steps share; see app.agent.llm.adapter.

        ``checkpoints`` saves the answer after every step; given one that holds a checkpoint,
        the answer resumes from it instead of starting over (app.agent.checkpoint).

        ``saved_tables`` (with their source datasets, ``saved_sources``) are tables kept
        earlier in the conversation, loaded like datasets. ``keep_table`` stores the tables
        this answer's code saves; without it, save_table keeps nothing.

        ``min_group_size`` > 0 hides aggregates over fewer rows of data about people from
        the model (app.executor.base.SmallGroupRule); it applies only with privacy on.
        """
        if self._generator is None:
            raise AgentUnavailableError("The language model is not configured.")
        started = time.perf_counter()
        stream = AnswerStream(emit)

        async with _temporary_directory() as workdir, self._session() as session:
            views = assign_variables(
                datasets,
                self._settings.executor_eager_load_max_bytes,
                saved_tables,
                saved_sources,
            )
            source = self._parquet or RunLocalFiles(self._storage, workdir)
            privacy = await self._privacy(views, source, emit)
            toolbox = AgentToolbox(
                views,
                DatasetFiles(source),
                session,
                record_artifact,
                stream.emit,
                self._settings,
                save_table=_with_lineage(keep_table, privacy) if keep_table else None,
                min_group_size=min_group_size if self._settings.privacy_enabled else 0,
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
            reviewer = self._review_generator
            if reviewer is not None and privacy is not None:
                reviewer = privacy.guard(reviewer)
            planner = DeepAnalysis(generator, reviewer) if deep else None
            saved = await checkpoints.load() if checkpoints is not None else None
            if saved is not None:
                plan = Plan(saved.plan)  # the plan was shown before the interruption
                await self._resume(saved, toolbox, emit)
            else:
                plan = await planner.plan(defined, views) if planner else Plan()
                if plan.steps:
                    await stream.emit(PlanEvent(steps=plan.steps))
            progress = (
                saved.progress()
                if saved is not None
                else Progress(plan=plan.steps, earlier_usage=plan.usage)
            )
            hooks: dict[HookPoint, list[Hook]] = {}
            if checkpoints is not None:
                hooks["after_tool"] = [SaveAfterEachStep(checkpoints, progress, toolbox.snapshot)]
                hooks["before_run"] = [RestoreOnce(saved)]
            agent = Agent(
                chat_generator=self._within_budget(generator),
                tools=toolbox.tools(),
                system_prompt=SYSTEM_PROMPT,
                max_agent_steps=(
                    self._settings.agent_deep_max_steps if deep else self._settings.agent_max_steps
                ),
                hooks=hooks or None,
                # ask_user ends the turn with a question for the user.
                exit_conditions=["text", ASK_USER],
            )
            asked = with_plan(defined, plan.steps) if deep else defined
            # Resuming, these are replaced by the saved messages (RestoreOnce).
            messages = [*recent, ChatMessage.from_user(asked)]
            step_kwargs = self._generation_kwargs(cache_scope)
            # The stage the answer is in (resuming: the one it was interrupted in).
            stage = progress.stage
            if toolbox.clarification is not None:
                # Interrupted after asking the user: nothing more to run.
                result = _asked(toolbox.clarification, saved)
            else:
                result = await self._run(agent, messages, stream, step_kwargs)
            usage = progress.earlier_usage + TokenUsage.of_agent_result(result)
            asked_user = result.get("exit_reason") == ASK_USER and toolbox.clarification is not None

            # What the model had in front of it besides tool output: figures it may quote.
            known = [asked, *(m.text or "" for m in recent)]
            if stage == "work" and result.get("exit_reason") not in (_MAX_STEPS, ASK_USER):
                progress.begin("verify", usage)
                result, extra = await self._enforce_figures(
                    result, toolbox, known, agent, stream, step_kwargs, progress
                )
                usage = usage + extra
            if planner is not None and stage != "revise" and not asked_user:
                result, extra = await self._review(
                    planner,
                    plan,
                    defined,
                    toolbox,
                    result,
                    agent,
                    stream,
                    step_kwargs,
                    known,
                    progress,
                    usage,
                )
                usage = usage + extra
            reprompted = progress.reprompted
            analysis = progress.analysis if deep else None
            partial = None
            if result.get("exit_reason") == _MAX_STEPS:
                partial = await write_up_partial(
                    generator, defined, toolbox.trace, stream, self._generation_kwargs()
                )
                usage = usage + (partial[1] if partial else TokenUsage())
            if privacy is not None:
                await privacy.annotate(toolbox.trace, question)

        last: ChatMessage = result["last_message"]
        clarification = toolbox.clarification if asked_user else None
        if clarification is not None:
            answer = str(clarification["question"])
            await stream.reset()  # narration that came with the question is not the answer
        elif partial is not None:
            answer = partial[0]  # what the analysis established before the step limit
        elif result.get("exit_reason") == _MAX_STEPS:
            answer = MAX_STEPS_ANSWER
            await stream.reset()
        else:
            answer = (last.text or "").strip()
            if result.get("exit_reason") == _CUT_OFF:
                answer += CUT_OFF_NOTE
        figure_check = (
            FigureCheck()  # a question states no findings
            if clarification is not None
            else check_figures(answer, tool_texts(toolbox.trace, toolbox.outputs), known)
        )
        outcome = AgentOutcome(
            answer=answer,
            model=str(last.meta.get("model") or self._settings.llm_model),
            usage=usage,
            latency_ms=int((time.perf_counter() - started) * 1000),
            tool_calls=toolbox.trace,
            artifact_ids=toolbox.artifact_ids,
            verified=toolbox.successful_code_runs > 0,
            reprompted=reprompted,
            partial=partial is not None,
            figures=figure_check,
            privacy=privacy,
            analysis=analysis,
            clarification=clarification,
        )
        logger.info(
            "agent_answered",
            model=outcome.model,
            tool_calls=len(outcome.tool_calls),
            verified=outcome.verified,
            reprompted=reprompted,
            figures_outside_code=outcome.figures_outside_code,
            exit_reason=result.get("exit_reason"),
            asked_user=clarification is not None,
            latency_ms=outcome.latency_ms,
        )
        return outcome

    async def _resume(self, saved: Checkpoint, toolbox: AgentToolbox, emit: EmitEvent) -> None:
        """Pick up an interrupted answer: its tool progress, and the session's variables."""
        logger.info("agent_resumed", stage=saved.stage, steps=saved.step_count)
        toolbox.restore(saved.toolbox)
        # The interrupted attempt may have left a draft on screen: it will not be the answer.
        await emit(AnswerResetEvent())
        await emit(NoteEvent(RESUMED_NOTE))
        if self._settings.executor_sessions:
            await toolbox.replay()

    async def _enforce_figures(
        self,
        result: dict[str, Any],
        toolbox: AgentToolbox,
        known: list[str],
        agent: Agent,
        stream: AnswerStream,
        step_kwargs: dict[str, Any],
        progress: Progress,
    ) -> tuple[dict[str, Any], TokenUsage]:
        """Send the answer back once if it states figures found nowhere.

        Returns the (possibly new) result and the extra usage; ``progress`` records whether
        it was sent back.
        """
        mode = self._settings.agent_figure_check
        if mode == "off":
            return result, TokenUsage()
        draft = result["last_message"].text or ""
        check = check_figures(draft, tool_texts(toolbox.trace, toolbox.outputs), known)
        if not check.unsupported or mode == "record":
            return result, TokenUsage()
        logger.info(
            "agent_reprompted_to_verify",
            figures=len(check.unsupported),
            code_ran=toolbox.successful_code_runs > 0,
        )
        progress.reprompted = True
        # The draft was streamed; it will be replaced by the checked answer.
        await stream.reset()
        prompt = (
            UNSUPPORTED_FIGURES_PROMPT.format(figures=", ".join(check.unsupported))
            if toolbox.successful_code_runs
            else VERIFY_PROMPT
        )
        follow_up = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)]
        result = await self._run(
            agent, [*follow_up, ChatMessage.from_user(prompt)], stream, step_kwargs
        )
        return result, TokenUsage.of_agent_result(result)

    async def _review(
        self,
        planner: DeepAnalysis,
        plan: Plan,
        question: str,
        toolbox: AgentToolbox,
        result: dict[str, Any],
        agent: Agent,
        stream: AnswerStream,
        step_kwargs: dict[str, Any],
        known: list[str],
        progress: Progress,
        usage: TokenUsage,
    ) -> tuple[dict[str, Any], TokenUsage]:
        """Review the draft; revise once if the reviewer found issues.

        The reviewer gets the deterministic findings too (figures no output supports), as
        facts to weigh rather than something it has to notice on its own. The analysis
        record goes on ``progress``; returns the (possibly revised) result and the extra
        usage (``usage`` is what the answer spent before the review).
        """
        progress.analysis = {"mode": "deep", "plan": plan.steps, "review": None}
        if result.get("exit_reason") == _MAX_STEPS:
            return result, TokenUsage()
        draft = (result["last_message"].text or "").strip()
        texts = tool_texts(toolbox.trace, toolbox.outputs)
        findings = review_findings(check_figures(draft, texts, known), toolbox)
        review = await planner.review(
            question, plan.steps, toolbox.trace, draft, toolbox.outputs, findings
        )
        extra = review.usage
        revised = bool(review.issues)
        progress.analysis["review"] = {
            "ok": review.ok,
            "issues": review.issues,
            "revised": revised,
            "findings": findings,
            "reviewer": review.model,
        }
        # Before the revision streams, so the user sees why the draft is being replaced.
        await stream.emit(ReviewEvent(ok=review.ok, issues=review.issues, revised=revised))
        if revised:
            logger.info("deep_answer_revised", issues=len(review.issues))
            progress.begin("revise", usage + extra)
            await stream.reset()
            follow_up = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)]
            issues = "\n".join(f"- {issue}" for issue in review.issues)
            prompt = ChatMessage.from_user(REVISE_PROMPT.format(issues=issues))
            result = await self._run(agent, [*follow_up, prompt], stream, step_kwargs)
            extra = extra + TokenUsage.of_agent_result(result)
        return result, extra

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
        self,
        agent: Agent,
        messages: list[ChatMessage],
        stream: AnswerStream,
        generation_kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        """Run the agent; an answer cut off by the output limit is asked for again once.

        Thinking models count their reasoning towards the limit, so a long answer can stop
        after a few words. The retry has twice the room and the results so far; its usage
        includes the cut-off attempt's. If it is cut off too, the caller marks the answer.
        """
        result = await self._attempt(agent, messages, stream, generation_kwargs)
        if result.get("exit_reason") != _CUT_OFF:
            return result
        limit = int(generation_kwargs.get("max_tokens") or self._settings.llm_max_tokens)
        logger.warning("agent_answer_cut_off", max_tokens=limit)
        await stream.reset()  # the fragment was streamed; the full answer replaces it
        # The conversation so far, without the cut-off reply.
        kept = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)][:-1]
        roomier = {**generation_kwargs, "max_tokens": min(2 * limit, _CUT_OFF_MAX_TOKENS)}
        retry = await self._attempt(
            agent, [*kept, ChatMessage.from_user(CUT_OFF_PROMPT)], stream, roomier
        )
        retry["token_usage"] = add_usage(result.get("token_usage"), retry.get("token_usage"))
        return retry

    async def _attempt(
        self,
        agent: Agent,
        messages: list[ChatMessage],
        stream: AnswerStream,
        generation_kwargs: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            result = await agent.run_async(
                messages=messages,
                streaming_callback=stream.on_chunk,
                generation_kwargs=generation_kwargs,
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

    def _generation_kwargs(self, cache_scope: str | None = None) -> dict[str, Any]:
        """Neutral generation settings; ProviderAdapter translates them per provider.

        Only agent steps pass ``cache_scope``: each step re-sends the previous step's
        prompt, so the cache write pays off. One-off calls (plan, review, wrap-up) are not
        marked, since a cache write nothing reads costs more than no cache.
        """
        kwargs: dict[str, Any] = {
            "temperature": self._settings.llm_temperature,
            "max_tokens": self._settings.llm_max_tokens,
        }
        if cache_scope is not None:
            kwargs[CACHE_KEY] = cache_key(cache_scope)
        return kwargs


def _with_lineage(keep_table: KeepTable, privacy: PrivacySession | None) -> SaveTable:
    """``keep_table`` given the values of the answer's personal-data columns, so a saved
    table's columns holding them are marked as personal data whatever they are called."""

    async def save(table: TableFile, sources: frozenset[uuid.UUID]) -> SavedTable:
        known = privacy.vault.known_entities if privacy is not None else {}
        return await keep_table(table, sources, known)

    return save


def _asked(clarification: dict[str, Any], saved: Checkpoint | None) -> dict[str, Any]:
    """The agent result of a turn that had asked the user before it was interrupted."""
    return {
        "exit_reason": ASK_USER,
        "last_message": ChatMessage.from_assistant(str(clarification["question"])),
        "messages": saved.chat_messages if saved is not None else [],
        "token_usage": saved.token_usage if saved is not None else {},
    }


def review_findings(check: FigureCheck, toolbox: AgentToolbox) -> list[str]:
    """What the automated checks found in a draft, in words for the reviewer."""
    findings = []
    if check.unsupported:
        figures = ", ".join(check.unsupported)
        if toolbox.successful_code_runs:
            findings.append(f"These figures in the draft appear in no code output: {figures}.")
        else:
            findings.append(f"No code ran successfully, yet the draft states: {figures}.")
    return findings


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    path = Path(
        await anyio.to_thread.run_sync(functools.partial(tempfile.mkdtemp, prefix="bella-agent-"))
    )
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

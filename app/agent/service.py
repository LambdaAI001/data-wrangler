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
from app.agent.events import EmitEvent, PrivacyEvent
from app.agent.prompts import MAX_STEPS_ANSWER, SYSTEM_PROMPT, VERIFY_PROMPT
from app.agent.streaming import AnswerStream
from app.agent.tools import AgentToolbox, RecordArtifact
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


class AgentUnavailableError(ServiceUnavailableError):
    code = "llm_unavailable"


@dataclass(frozen=True, slots=True)
class HistoryMessage:
    role: Literal["user", "assistant"]
    content: str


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
    privacy: PrivacySession | None = None
    """The answer's privacy session (masking summary; reused to mask follow-ups)."""


class AgentService:
    def __init__(
        self,
        settings: Settings,
        generator: ChatGenerator | None,
        executor: CodeExecutor,
        storage: ObjectStore,
        parquet: ParquetSource | None = None,
        detector: PiiDetector | None = None,
    ) -> None:
        """``parquet`` is a shared cache (workers); without one each run downloads afresh."""
        self._settings = settings
        self._generator = generator
        self._executor = executor
        self._storage = storage
        self._parquet = parquet
        self._detector = detector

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
    ) -> AgentOutcome:
        """Answer ``question``, emitting tool events and the draft answer text as they happen.

        Safety net: if the model answers without running any code, it is asked once to
        verify its answer with run_python before the answer is accepted.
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
            agent = Agent(
                chat_generator=privacy.guard(self._generator) if privacy else self._generator,
                tools=toolbox.tools(),
                system_prompt=SYSTEM_PROMPT,
                max_agent_steps=self._settings.agent_max_steps,
            )
            messages = [*self._history_messages(history), ChatMessage.from_user(question)]
            result = await self._run(agent, messages, stream)
            usage = _Usage.of(result)
            reprompted = False

            if toolbox.code_runs == 0 and result.get("exit_reason") != _MAX_STEPS:
                reprompted = True
                logger.info("agent_reprompted_to_verify")
                # The unverified answer was streamed as a draft; it will be replaced.
                await stream.reset()
                follow_up = [m for m in result["messages"] if not m.is_from(ChatRole.SYSTEM)]
                result = await self._run(
                    agent, [*follow_up, ChatMessage.from_user(VERIFY_PROMPT)], stream
                )
                usage = usage + _Usage.of(result)
            if privacy is not None:
                await privacy.annotate(toolbox.trace)

        last: ChatMessage = result["last_message"]
        if result.get("exit_reason") == _MAX_STEPS:
            answer = MAX_STEPS_ANSWER
            await stream.reset()
        else:
            answer = (last.text or "").strip()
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
            privacy=privacy,
        )
        logger.info(
            "agent_answered",
            model=outcome.model,
            tool_calls=len(outcome.tool_calls),
            verified=outcome.verified,
            reprompted=reprompted,
            exit_reason=result.get("exit_reason"),
            latency_ms=outcome.latency_ms,
        )
        return outcome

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
                generation_kwargs={
                    "temperature": self._settings.llm_temperature,
                    "max_tokens": self._settings.llm_max_tokens,
                },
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

    def _history_messages(self, history: Sequence[HistoryMessage]) -> list[ChatMessage]:
        window = self._settings.agent_history_messages
        recent = list(history)[-window:] if window else []
        return [
            ChatMessage.from_user(m.content)
            if m.role == "user"
            else ChatMessage.from_assistant(m.content)
            for m in recent
            if m.content
        ]


@dataclass(frozen=True, slots=True)
class _Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @classmethod
    def of(cls, result: dict[str, Any]) -> "_Usage":
        usage = result.get("token_usage") or {}
        return cls(int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0)))

    def __add__(self, other: "_Usage") -> "_Usage":
        return _Usage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
        )


@asynccontextmanager
async def _temporary_directory() -> AsyncIterator[Path]:
    path = Path(
        await anyio.to_thread.run_sync(functools.partial(tempfile.mkdtemp, prefix="bella-agent-"))
    )
    try:
        yield path
    finally:
        await anyio.to_thread.run_sync(functools.partial(shutil.rmtree, path, ignore_errors=True))

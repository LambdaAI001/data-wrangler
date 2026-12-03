"""Running one conversation turn in a worker and publishing it as stream events.

Events are ``(name, data)`` pairs; their names and fields are the public streaming
contract (see the conversations API). They go to the turn's Redis stream, which the API
relays to the client. The outcome is always saved, as an answer or as an error.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import structlog
from opentelemetry import trace
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.events import (
    AgentEvent,
    AnswerDeltaEvent,
    AnswerResetEvent,
    ArtifactEvent,
    PrivacyEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from app.agent.follow_ups import FollowUpSuggester
from app.agent.service import AgentOutcome, AgentService
from app.core.config import Settings
from app.core.errors import AppError
from app.core.metrics import LLM_COST, LLM_TOKENS, TURN_DURATION, TURNS
from app.db.models import Artifact, Job, Message, MessageRole
from app.executor import ArtifactFile
from app.infra.turn_events import TurnEvents
from app.repositories.artifacts import ArtifactRepository
from app.repositories.conversations import ConversationRepository
from app.services.artifacts import ArtifactService
from app.services.audit import AuditLog
from app.services.conversations import Turn, TurnLoader
from app.services.usage import estimate_cost

logger = structlog.get_logger(__name__)

SendEvent = Callable[[str, dict[str, Any]], Awaitable[None]]

_TIMEOUT = ("agent_timeout", "The answer took too long and was stopped.")
_INTERRUPTED = ("interrupted", "The server stopped before the answer was finished.")
_UNEXPECTED = ("internal_error", "An unexpected error occurred.")


class TurnRunner:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        agent: AgentService,
        artifacts: ArtifactService,
        events: TurnEvents,
        settings: Settings,
        follow_ups: FollowUpSuggester | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._follow_ups = follow_ups if settings.follow_ups_enabled else None
        self._agent = agent
        self._artifacts = artifacts
        self._events = events
        self._settings = settings

    async def handle(self, job: Job) -> None:
        """Job handler: answer the turn named by the job, publishing its events."""
        message_id = uuid.UUID(job.payload["user_message_id"])
        async with self._session_factory() as session:
            turn = await TurnLoader(session, self._settings).load(message_id)
        if turn is None:
            logger.info("turn_job_skipped", user_message_id=str(message_id))
            return

        async def publish(event: str, data: dict[str, Any]) -> None:
            await self._events.publish(str(message_id), event, data)

        await self.run(turn, publish, job.payload.get("request_id"))

    async def abandoned(self, job: Job) -> None:
        """The worker died mid-answer: save the turn as interrupted and tell the client."""
        message_id = uuid.UUID(job.payload["user_message_id"])
        async with self._session_factory() as session:
            turn = await TurnLoader(session, self._settings).load(message_id)
        if turn is None:
            return
        await self._save(turn, None, _INTERRUPTED)
        code, message = _INTERRUPTED
        request_id = job.payload.get("request_id")
        await self._events.publish(
            str(message_id), "error", {"code": code, "message": message, "request_id": request_id}
        )
        await self._events.publish(str(message_id), "done", {})

    async def run(self, turn: Turn, send: SendEvent, request_id: str | None) -> None:
        """Answer the turn, streaming events through ``send``. Never raises."""
        structlog.contextvars.bind_contextvars(
            request_id=request_id, conversation_id=str(turn.conversation_id)
        )

        async def record_artifact(file: ArtifactFile) -> Artifact:
            return await self._artifacts.record(turn.workspace_id, turn.conversation_id, file)

        draft_open = False  # answer_delta sent and not yet reset

        async def emit(event: AgentEvent) -> None:
            nonlocal draft_open
            name, data = self._event(event)
            await send(name, data)
            if name == "answer_delta":
                draft_open = True
            elif name == "answer_reset":
                draft_open = False

        outcome: AgentOutcome | None = None
        error: tuple[str, str] | None = None
        try:
            with anyio.fail_after(self._settings.agent_run_timeout_s):
                outcome = await self._agent.answer(
                    turn.question,
                    history=turn.history,
                    datasets=turn.datasets,
                    record_artifact=record_artifact,
                    emit=emit,
                )
        except AppError as exc:
            error = (exc.code, exc.message)
        except TimeoutError:
            logger.warning("agent_run_timed_out")
            error = _TIMEOUT
        except anyio.get_cancelled_exc_class():
            with anyio.CancelScope(shield=True):
                await self._save(turn, None, _INTERRUPTED)
            raise
        except Exception:
            logger.exception("agent_run_failed")
            error = _UNEXPECTED

        message_id = await self._save(turn, outcome, error)
        self._observe(turn, outcome, error)
        if outcome is not None and message_id is not None:
            await send(
                "answer",
                {
                    "message_id": str(message_id),
                    "content": outcome.answer,
                    "model": outcome.model,
                    "verified": outcome.verified,
                    "artifact_ids": [str(a) for a in outcome.artifact_ids],
                    "prompt_tokens": outcome.prompt_tokens,
                    "completion_tokens": outcome.completion_tokens,
                    "latency_ms": outcome.latency_ms,
                    "cost_usd": _cost(self._settings, outcome),
                },
            )
            await self._send_follow_ups(turn, outcome, message_id, send)
        else:
            if draft_open:
                # The draft will never become an answer: tell the client to drop it.
                await send("answer_reset", {})
            code, message = error or _UNEXPECTED
            await send("error", {"code": code, "message": message, "request_id": request_id})
        await send("done", {})

    async def _send_follow_ups(
        self, turn: Turn, outcome: AgentOutcome, message_id: uuid.UUID, send: SendEvent
    ) -> None:
        """Suggest next questions, save them on the answer and stream them. Best effort."""
        if self._follow_ups is None or not outcome.answer.strip():
            return
        if self._settings.privacy_enabled and outcome.privacy is None:
            return  # never send unmasked text to the model
        vault = outcome.privacy.vault if outcome.privacy else None
        try:
            with anyio.fail_after(self._settings.follow_ups_timeout_s):
                questions = await self._follow_ups.suggest(
                    turn.question, outcome.answer, [d.name for d in turn.datasets], vault
                )
        except Exception as exc:  # noqa: BLE001  (suggestions are optional)
            logger.warning("follow_ups_failed", error=repr(exc))
            return
        if not questions:
            return
        try:
            async with self._session_factory() as session:
                await session.execute(
                    update(Message).where(Message.id == message_id).values(follow_ups=questions)
                )
                await session.commit()
        except Exception:
            logger.exception("follow_ups_save_failed")
            return
        await send("follow_ups", {"message_id": str(message_id), "questions": questions})

    async def _save(
        self, turn: Turn, outcome: AgentOutcome | None, error: tuple[str, str] | None
    ) -> uuid.UUID | None:
        """Persist the assistant message; returns its id, or None if saving failed."""
        message = Message(
            workspace_id=turn.workspace_id,
            conversation_id=turn.conversation_id,
            position=turn.assistant_position,
            role=MessageRole.ASSISTANT,
            content=outcome.answer if outcome else "",
            tool_calls=outcome.tool_calls if outcome else None,
            model=outcome.model if outcome else None,
            prompt_tokens=outcome.prompt_tokens if outcome else None,
            completion_tokens=outcome.completion_tokens if outcome else None,
            latency_ms=outcome.latency_ms if outcome else None,
            cost_usd=(
                estimate_cost(
                    self._settings, outcome.model, outcome.prompt_tokens, outcome.completion_tokens
                )
                if outcome
                else None
            ),
            error_message=error[1] if error else None,
            privacy=outcome.privacy.summary if outcome and outcome.privacy else None,
        )
        try:
            async with self._session_factory() as session:
                ConversationRepository(session).add_message(message)
                await session.flush()
                if outcome is not None:
                    await ArtifactRepository(session).link_to_message(
                        turn.workspace_id, outcome.artifact_ids, message.id
                    )
                if message.privacy is not None:
                    # Evidence that the control ran: counts by type, never values.
                    AuditLog(session).record(
                        workspace_id=turn.workspace_id,
                        actor_id=None,
                        action="privacy.masked",
                        resource_type="message",
                        resource_id=message.id,
                        details=message.privacy,
                    )
                await session.commit()
        except Exception:
            logger.exception("assistant_message_save_failed")
            return None
        return message.id

    def _observe(
        self, turn: Turn, outcome: AgentOutcome | None, error: tuple[str, str] | None
    ) -> None:
        """Turn metrics, and the outcome on the job's span. Ids go on spans, not metrics."""
        span = trace.get_current_span()
        span.set_attribute("bella.conversation_id", str(turn.conversation_id))
        if outcome is None:
            code = (error or _UNEXPECTED)[0]
            TURNS.add(1, {"outcome": code})
            span.set_attribute("bella.turn.error", code)
            return
        attributes = {"outcome": "answered", "model": outcome.model}
        TURNS.add(1, attributes)
        TURN_DURATION.record(outcome.latency_ms / 1000, {"model": outcome.model})
        LLM_TOKENS.add(outcome.prompt_tokens, {"model": outcome.model, "type": "prompt"})
        LLM_TOKENS.add(outcome.completion_tokens, {"model": outcome.model, "type": "completion"})
        cost = _cost(self._settings, outcome)
        if cost is not None:
            LLM_COST.add(cost, {"model": outcome.model})
        span.set_attributes(
            {
                "bella.model": outcome.model,
                "bella.verified": outcome.verified,
                "bella.reprompted": outcome.reprompted,
                "bella.tool_calls": len(outcome.tool_calls),
                "gen_ai.usage.input_tokens": outcome.prompt_tokens,
                "gen_ai.usage.output_tokens": outcome.completion_tokens,
            }
        )

    def _event(self, event: AgentEvent) -> tuple[str, dict[str, Any]]:
        match event:
            case ToolCallEvent():
                return "tool_call", {
                    "call_id": event.call_id,
                    "tool": event.tool,
                    "arguments": event.arguments,
                }
            case ToolResultEvent():
                return "tool_result", {
                    "call_id": event.call_id,
                    "tool": event.tool,
                    "output": event.output,
                    "is_error": event.is_error,
                    "duration_ms": event.duration_ms,
                }
            case ArtifactEvent():
                return "artifact", {
                    "call_id": event.call_id,
                    "artifact_id": str(event.artifact_id),
                    "filename": event.filename,
                    "content_type": event.content_type,
                    "url": f"{self._settings.api_v1_prefix}/artifacts/{event.artifact_id}",
                }
            case AnswerDeltaEvent():
                return "answer_delta", {"text": event.text}
            case AnswerResetEvent():
                return "answer_reset", {}
            case PrivacyEvent():
                return "privacy", {"counts": event.counts, "total": sum(event.counts.values())}


def _cost(settings: Settings, outcome: AgentOutcome) -> float | None:
    cost = estimate_cost(settings, outcome.model, outcome.prompt_tokens, outcome.completion_tokens)
    return None if cost is None else float(cost)

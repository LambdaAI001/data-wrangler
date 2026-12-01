"""Running one conversation turn in the background and reporting it as stream events.

Events are ``(name, data)`` pairs; their names and fields are the public streaming
contract (see the conversations API). The run continues if the client disconnects, and
its outcome is always saved, as an answer or as an error.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.events import AgentEvent, ArtifactEvent, ToolCallEvent, ToolResultEvent
from app.agent.service import AgentOutcome, AgentService, AgentUnavailableError
from app.core.config import Settings
from app.core.errors import AppError
from app.db.models import Artifact, Message, MessageRole
from app.executor import ArtifactFile
from app.repositories.artifacts import ArtifactRepository
from app.repositories.conversations import ConversationRepository
from app.services.artifacts import ArtifactService
from app.services.conversations import Turn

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
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._agent = agent
        self._artifacts = artifacts
        self._settings = settings

    def ensure_available(self) -> None:
        """Fail before anything is saved when no language model is configured."""
        if not self._agent.available:
            raise AgentUnavailableError("The language model is not configured.")

    async def run(self, turn: Turn, send: SendEvent, request_id: str | None) -> None:
        """Answer the turn, streaming events through ``send``. Never raises."""
        structlog.contextvars.bind_contextvars(
            request_id=request_id, conversation_id=str(turn.conversation_id)
        )

        async def record_artifact(file: ArtifactFile) -> Artifact:
            return await self._artifacts.record(turn.workspace_id, turn.conversation_id, file)

        async def emit(event: AgentEvent) -> None:
            await send(*self._event(event))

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
                },
            )
        else:
            code, message = error or _UNEXPECTED
            await send("error", {"code": code, "message": message, "request_id": request_id})
        await send("done", {})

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
            error_message=error[1] if error else None,
        )
        try:
            async with self._session_factory() as session:
                ConversationRepository(session).add_message(message)
                await session.flush()
                if outcome is not None:
                    await ArtifactRepository(session).link_to_message(
                        turn.workspace_id, outcome.artifact_ids, message.id
                    )
                await session.commit()
        except Exception:
            logger.exception("assistant_message_save_failed")
            return None
        return message.id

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

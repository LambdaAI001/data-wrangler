"""Conversations: creation, reading, and starting a turn (saving the user's message)."""

import re
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.glossary import GlossaryEntry
from app.agent.service import HistoryMessage
from app.auth.permissions import Permission
from app.core.config import Settings
from app.core.errors import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from app.db.models import (
    Conversation,
    Dataset,
    DatasetStatus,
    Message,
    MessageFeedback,
    MessageRole,
)
from app.infra.storage import ObjectStore
from app.jobs.queue import enqueue
from app.repositories.conversations import ConversationRepository
from app.repositories.datasets import DatasetRepository
from app.services.audit import AuditLog
from app.services.glossary import glossary_entries
from app.services.usage import UsageService
from app.services.workspaces import WorkspaceContext

logger = structlog.get_logger(__name__)

TURN_JOB = "turn.run"

_TITLE_CHARS = 80
# The composer's dataset hint ("Using @sales and @costs: …") is left out of titles.
_DATASET_HINT = re.compile(r"^Using @.+?: (?=\S)", re.DOTALL)


def conversation_title(question: str) -> str:
    title = _DATASET_HINT.sub("", question, count=1).strip()
    return (title[:1].upper() + title[1:])[:_TITLE_CHARS]


@dataclass(frozen=True, slots=True)
class ConversationView:
    conversation: Conversation
    dataset_ids: list[uuid.UUID]
    messages: Sequence[Message] = ()
    artifacts_by_message: dict[uuid.UUID, list[uuid.UUID]] = field(default_factory=dict)
    feedback_by_message: dict[uuid.UUID, MessageFeedback] = field(default_factory=dict)
    """The caller's own feedback on each answer."""


@dataclass(frozen=True, slots=True)
class Turn:
    """Everything a background agent run needs; plain data, safe to use after the request."""

    workspace_id: uuid.UUID
    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    assistant_position: int
    question: str
    history: list[HistoryMessage]
    datasets: list[Dataset]
    glossary: list[GlossaryEntry] = field(default_factory=list)


class ConversationService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._conversations = ConversationRepository(session)
        self._datasets = DatasetRepository(session)
        self._settings = settings
        self._audit = AuditLog(session)

    @property
    def session(self) -> AsyncSession:
        return self._session

    @property
    def repository(self) -> ConversationRepository:
        return self._conversations

    async def create(
        self, workspace: WorkspaceContext, title: str | None, dataset_ids: Sequence[uuid.UUID]
    ) -> ConversationView:
        wanted = list(dict.fromkeys(dataset_ids))  # de-duplicate, keep order
        if wanted:
            found = await self._datasets.list(workspace.id, limit=len(wanted), offset=0, ids=wanted)
            missing = sorted(set(wanted) - {d.id for d in found}, key=str)
            if missing:
                raise NotFoundError(
                    "One or more datasets were not found.",
                    details={"dataset_ids": [str(m) for m in missing]},
                )
        conversation = Conversation(
            workspace_id=workspace.id, title=title, created_by=workspace.user_id
        )
        self._conversations.add(conversation)
        await self._conversations.flush()
        await self._conversations.set_datasets(conversation.id, wanted)
        self._audit.record_for(
            workspace,
            "conversation.created",
            "conversation",
            conversation.id,
            {"dataset_ids": [str(d) for d in wanted]},
        )
        await self._session.commit()
        return ConversationView(conversation, wanted)

    async def get(
        self, workspace: WorkspaceContext, conversation_id: uuid.UUID
    ) -> ConversationView:
        conversation = await self._get(workspace, conversation_id)
        artifacts: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
        for artifact in await self._conversations.artifacts(conversation.id):
            if artifact.message_id is not None:
                artifacts[artifact.message_id].append(artifact.id)
        return ConversationView(
            conversation,
            await self._conversations.dataset_ids(conversation.id),
            await self._conversations.messages(conversation.id),
            dict(artifacts),
            await self._conversations.feedback_by_user(conversation.id, workspace.user_id),
        )

    async def set_feedback(
        self,
        workspace: WorkspaceContext,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        rating: int | None,
        comment: str | None,
    ) -> None:
        """Rate an answer in a conversation the caller can see (None clears the rating)."""
        conversation = await self._get(workspace, conversation_id)
        messages = await self._conversations.messages(conversation.id)
        if not any(m.id == message_id and m.role is MessageRole.ASSISTANT for m in messages):
            raise NotFoundError("Message not found.")
        if rating is None:
            await self._conversations.clear_feedback(message_id, workspace.user_id)
        else:
            await self._conversations.set_feedback(
                workspace.id, message_id, workspace.user_id, rating, comment
            )
        self._audit.record_for(
            workspace,
            "message.feedback",
            "message",
            message_id,
            {"rating": rating, "has_comment": bool(comment)},
        )
        await self._session.commit()

    async def list_mine(
        self, workspace: WorkspaceContext, *, limit: int, offset: int
    ) -> tuple[list[tuple[Conversation, int, datetime]], int]:
        return await self._conversations.list_for_user(
            workspace.id, workspace.user_id, limit=limit, offset=offset
        )

    async def delete(
        self, workspace: WorkspaceContext, conversation_id: uuid.UUID, storage: ObjectStore
    ) -> None:
        """Delete a conversation with its messages and charts. Only its creator may."""
        conversation = await self._get(workspace, conversation_id)
        if conversation.created_by != workspace.user_id:
            raise PermissionDeniedError(
                "Only the person who started this conversation can delete it."
            )
        messages = list(await self._conversations.messages(conversation.id))
        if messages and self._awaiting_answer(messages[-1]):
            raise ConflictError("Wait for the current answer to finish before deleting.")
        keys = [a.storage_key for a in await self._conversations.artifacts(conversation.id)]
        self._audit.record_for(
            workspace,
            "conversation.deleted",
            "conversation",
            conversation.id,
            {"messages": len(messages), "artifacts": len(keys)},
        )
        await self._conversations.delete(conversation)  # messages and artifacts cascade
        await self._session.commit()
        for key in keys:  # after the commit: rows never point at missing files
            try:
                await storage.delete(key)
            except Exception:  # an orphaned chart must not fail the request
                logger.warning("artifact_delete_failed", key=key, exc_info=True)

    async def start_turn(
        self,
        workspace: WorkspaceContext,
        conversation_id: uuid.UUID,
        content: str,
        request_id: str | None = None,
        mode: str = "quick",
    ) -> uuid.UUID:
        """Save the user's message and queue the agent's answer; returns the message id,
        which also identifies the turn's event stream.

        Only one answer per conversation is generated at a time. A pending turn older than
        the run timeout is treated as abandoned (e.g. the server restarted) and unblocks.
        """
        question = content.strip()
        if not question:
            raise BadRequestError("The message is empty.")
        if len(question) > self._settings.message_max_chars:
            raise BadRequestError(
                "The message is too long.",
                details={"max_chars": self._settings.message_max_chars},
            )
        conversation = await self._get(workspace, conversation_id)
        if conversation.created_by != workspace.user_id:
            # Admins may read others' conversations, but only the creator may continue one.
            raise PermissionDeniedError(
                "Only the person who started this conversation can add to it."
            )
        await UsageService(self._session).check_budget(workspace.id)
        history_rows = list(await self._conversations.messages(conversation.id))
        if history_rows and self._awaiting_answer(history_rows[-1]):
            raise ConflictError("An answer is still being generated for this conversation.")

        position = history_rows[-1].position + 1 if history_rows else 0
        message = Message(
            # Assigned here, not at flush: the job enqueued below must carry the real id.
            id=uuid.uuid4(),
            workspace_id=workspace.id,
            conversation_id=conversation.id,
            position=position,
            role=MessageRole.USER,
            content=question,
        )
        self._conversations.add_message(message)
        if conversation.title is None:
            conversation.title = conversation_title(question)
        # The question itself is not audited (it may be sensitive); its size is.
        self._audit.record_for(
            workspace, "message.created", "conversation", conversation.id, {"chars": len(question)}
        )
        # One attempt: re-running half an answer would confuse the client and cost tokens.
        enqueue(
            self._session,
            TURN_JOB,
            {"user_message_id": str(message.id), "request_id": request_id, "mode": mode},
            max_attempts=1,
        )
        try:
            await self._session.commit()
        except IntegrityError as exc:  # a concurrent request took this position
            await self._session.rollback()
            raise ConflictError(
                "An answer is still being generated for this conversation."
            ) from exc

        return message.id

    async def turn_events_visible(
        self, workspace: WorkspaceContext, conversation_id: uuid.UUID, message_id: uuid.UUID
    ) -> None:
        """Raise unless ``message_id`` is a user message in a conversation the caller can see."""
        await self._get(workspace, conversation_id)
        messages = await self._conversations.messages(conversation_id)
        if not any(m.id == message_id and m.role is MessageRole.USER for m in messages):
            raise NotFoundError("Message not found.")

    async def _get(self, workspace: WorkspaceContext, conversation_id: uuid.UUID) -> Conversation:
        """A conversation the caller may see: their own, or any with read-all permission.

        Others' conversations are reported as not found, so ids cannot be probed.
        """
        conversation = await self._conversations.get(workspace.id, conversation_id)
        if conversation is None or not can_see_conversation(workspace, conversation.created_by):
            raise NotFoundError("Conversation not found.")
        return conversation

    def _awaiting_answer(self, last: Message) -> bool:
        if last.role is not MessageRole.USER:
            return False
        age = datetime.now(UTC) - last.created_at
        return age < timedelta(seconds=self._settings.longest_turn_s)


def can_see_conversation(workspace: WorkspaceContext, created_by: uuid.UUID | None) -> bool:
    return created_by == workspace.user_id or workspace.can(Permission.CONVERSATIONS_READ_ALL)


class TurnLoader:
    """Worker side: rebuild a turn from the database, given its user message."""

    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self._session = session
        self._conversations = ConversationRepository(session)
        self._datasets = DatasetRepository(session)
        self._settings = settings

    async def load(self, user_message_id: uuid.UUID) -> Turn | None:
        """The turn, or None if it no longer needs an answer (deleted or already answered)."""
        message = await self._session.get(Message, user_message_id)
        if message is None or message.role is not MessageRole.USER:
            return None
        rows = list(await self._conversations.messages(message.conversation_id))
        if any(row.position > message.position for row in rows):
            return None  # answered already (e.g. this job was handed back at shutdown)
        conversation = await self._conversations.get(message.workspace_id, message.conversation_id)
        if conversation is None:
            return None
        scoped = await self._conversations.dataset_ids(conversation.id)
        datasets = await self._datasets.list(
            conversation.workspace_id,
            limit=self._settings.agent_max_datasets,
            offset=0,
            status=DatasetStatus.READY,
            ids=scoped or None,
        )
        return Turn(
            workspace_id=conversation.workspace_id,
            conversation_id=conversation.id,
            user_message_id=message.id,
            assistant_position=message.position + 1,
            question=message.content,
            history=[
                HistoryMessage(row.role.value, row.content)
                for row in rows
                if row.position < message.position and row.content and row.error_message is None
            ],
            datasets=list(datasets),
            glossary=await glossary_entries(self._session, conversation.workspace_id),
        )

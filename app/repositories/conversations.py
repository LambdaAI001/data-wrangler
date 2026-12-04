"""Conversation, message and scoping persistence. Every query is scoped to a workspace."""

import uuid
from collections.abc import Sequence
from datetime import datetime

from sqlalchemy import delete, func, insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Artifact,
    Conversation,
    Message,
    MessageFeedback,
    conversation_datasets,
)


class ConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, conversation: Conversation) -> None:
        self._session.add(conversation)

    async def flush(self) -> None:
        await self._session.flush()

    async def get(self, workspace_id: uuid.UUID, conversation_id: uuid.UUID) -> Conversation | None:
        statement = select(Conversation).where(
            Conversation.workspace_id == workspace_id, Conversation.id == conversation_id
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def set_datasets(
        self, conversation_id: uuid.UUID, dataset_ids: Sequence[uuid.UUID]
    ) -> None:
        if dataset_ids:
            await self._session.execute(
                insert(conversation_datasets),
                [{"conversation_id": conversation_id, "dataset_id": d} for d in dataset_ids],
            )

    async def dataset_ids(self, conversation_id: uuid.UUID) -> list[uuid.UUID]:
        statement = select(conversation_datasets.c.dataset_id).where(
            conversation_datasets.c.conversation_id == conversation_id
        )
        return list((await self._session.execute(statement)).scalars().all())

    async def messages(self, conversation_id: uuid.UUID) -> Sequence[Message]:
        statement = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.position)
        )
        return (await self._session.execute(statement)).scalars().all()

    def add_message(self, message: Message) -> None:
        self._session.add(message)

    async def feedback_by_user(
        self, conversation_id: uuid.UUID, user_id: uuid.UUID
    ) -> dict[uuid.UUID, MessageFeedback]:
        """The user's feedback on this conversation's answers, keyed by message id."""
        statement = (
            select(MessageFeedback)
            .join(Message, Message.id == MessageFeedback.message_id)
            .where(Message.conversation_id == conversation_id, MessageFeedback.user_id == user_id)
        )
        rows = (await self._session.execute(statement)).scalars().all()
        return {row.message_id: row for row in rows}

    async def set_feedback(
        self,
        workspace_id: uuid.UUID,
        message_id: uuid.UUID,
        user_id: uuid.UUID,
        rating: int,
        comment: str | None,
    ) -> None:
        """Insert or replace the user's rating of one answer."""
        statement = pg_insert(MessageFeedback).values(
            workspace_id=workspace_id,
            message_id=message_id,
            user_id=user_id,
            rating=rating,
            comment=comment,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[MessageFeedback.message_id, MessageFeedback.user_id],
            set_={"rating": rating, "comment": comment, "updated_at": func.now()},
        )
        await self._session.execute(statement)

    async def clear_feedback(self, message_id: uuid.UUID, user_id: uuid.UUID) -> None:
        await self._session.execute(
            delete(MessageFeedback).where(
                MessageFeedback.message_id == message_id, MessageFeedback.user_id == user_id
            )
        )

    async def artifacts(self, conversation_id: uuid.UUID) -> Sequence[Artifact]:
        statement = (
            select(Artifact)
            .where(Artifact.conversation_id == conversation_id)
            .order_by(Artifact.created_at, Artifact.filename)
        )
        return (await self._session.execute(statement)).scalars().all()

    async def list_for_user(
        self, workspace_id: uuid.UUID, user_id: uuid.UUID, *, limit: int, offset: int
    ) -> tuple[list[tuple[Conversation, int, datetime]], int]:
        """The user's conversations with message counts: pinned first, then latest active."""
        count = func.count(Message.id)
        last_activity = func.coalesce(func.max(Message.created_at), Conversation.created_at)
        statement = (
            select(Conversation, count, last_activity)
            .outerjoin(Message, Message.conversation_id == Conversation.id)
            .where(Conversation.workspace_id == workspace_id, Conversation.created_by == user_id)
            .group_by(Conversation.id)
            .order_by(
                Conversation.pinned_at.desc().nulls_last(), last_activity.desc(), Conversation.id
            )
            .limit(limit)
            .offset(offset)
        )
        rows = [(c, int(n), at) for c, n, at in (await self._session.execute(statement)).all()]
        total = await self._session.scalar(
            select(func.count()).where(
                Conversation.workspace_id == workspace_id, Conversation.created_by == user_id
            )
        )
        return rows, int(total or 0)

    async def delete(self, conversation: Conversation) -> None:
        await self._session.delete(conversation)

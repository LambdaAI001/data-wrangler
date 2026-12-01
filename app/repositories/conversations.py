"""Conversation, message and scoping persistence. Every query is scoped to a workspace."""

import uuid
from collections.abc import Sequence

from sqlalchemy import insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Artifact, Conversation, Message, conversation_datasets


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

    async def artifacts(self, conversation_id: uuid.UUID) -> Sequence[Artifact]:
        statement = (
            select(Artifact)
            .where(Artifact.conversation_id == conversation_id)
            .order_by(Artifact.created_at, Artifact.filename)
        )
        return (await self._session.execute(statement)).scalars().all()

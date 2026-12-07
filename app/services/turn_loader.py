"""Worker side: rebuild a turn (question, history, datasets, glossary) from the database."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.service import HistoryMessage
from app.core.config import Settings
from app.db.models import DatasetStatus, Message, MessageRole
from app.repositories.conversations import ConversationRepository
from app.repositories.datasets import DatasetRepository
from app.services.conversations import Turn
from app.services.glossary import glossary_entries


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
                HistoryMessage(row.role.value, row.content, row.tool_calls or ())
                for row in rows
                if row.position < message.position and row.content and row.error_message is None
            ],
            datasets=list(datasets),
            glossary=await glossary_entries(self._session, conversation.workspace_id),
        )

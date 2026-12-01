"""Artifact persistence. Every query is scoped to a workspace."""

import uuid
from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Artifact, Conversation


class ArtifactRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, artifact: Artifact) -> None:
        self._session.add(artifact)

    async def get_with_owner(
        self, workspace_id: uuid.UUID, artifact_id: uuid.UUID
    ) -> tuple[Artifact, uuid.UUID | None] | None:
        """The artifact and the creator of its conversation (who may see it)."""
        statement = (
            select(Artifact, Conversation.created_by)
            .join(Conversation, Conversation.id == Artifact.conversation_id)
            .where(Artifact.workspace_id == workspace_id, Artifact.id == artifact_id)
        )
        row = (await self._session.execute(statement)).one_or_none()
        return (row[0], row[1]) if row else None

    async def link_to_message(
        self, workspace_id: uuid.UUID, artifact_ids: Sequence[uuid.UUID], message_id: uuid.UUID
    ) -> None:
        if not artifact_ids:
            return
        await self._session.execute(
            update(Artifact)
            .where(Artifact.workspace_id == workspace_id, Artifact.id.in_(artifact_ids))
            .values(message_id=message_id)
        )

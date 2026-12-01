"""Workspace persistence."""

import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Workspace


class WorkspaceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, workspace_id: uuid.UUID) -> Workspace | None:
        return await self._session.get(Workspace, workspace_id)

    async def create_if_missing(self, workspace_id: uuid.UUID, name: str) -> bool:
        """Insert the workspace unless it exists. Returns True if a row was created."""
        statement = (
            insert(Workspace)
            .values(id=workspace_id, name=name)
            .on_conflict_do_nothing(index_elements=[Workspace.id])
            .returning(Workspace.id)
        )
        result = await self._session.execute(statement)
        return result.scalar_one_or_none() is not None

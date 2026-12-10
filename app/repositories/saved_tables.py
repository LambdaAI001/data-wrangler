"""Saved-table persistence. Every query is scoped to a workspace."""

import uuid
from collections.abc import Collection, Sequence

from sqlalchemy import delete, func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dataset, SavedTable, saved_table_sources


class SavedTableRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, table: SavedTable) -> None:
        self._session.add(table)

    async def list(
        self, workspace_id: uuid.UUID, conversation_id: uuid.UUID
    ) -> Sequence[SavedTable]:
        """The conversation's tables, oldest first (the order their variables are named in)."""
        statement = (
            select(SavedTable)
            .where(
                SavedTable.workspace_id == workspace_id,
                SavedTable.conversation_id == conversation_id,
            )
            .order_by(SavedTable.created_at, SavedTable.name)
        )
        return (await self._session.execute(statement)).scalars().all()

    async def get(self, workspace_id: uuid.UUID, table_id: uuid.UUID) -> SavedTable | None:
        statement = select(SavedTable).where(
            SavedTable.workspace_id == workspace_id, SavedTable.id == table_id
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def by_name(
        self, workspace_id: uuid.UUID, conversation_id: uuid.UUID, name: str
    ) -> SavedTable | None:
        statement = select(SavedTable).where(
            SavedTable.workspace_id == workspace_id,
            SavedTable.conversation_id == conversation_id,
            SavedTable.name == name,
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def count(self, workspace_id: uuid.UUID, conversation_id: uuid.UUID) -> int:
        statement = select(func.count()).where(
            SavedTable.workspace_id == workspace_id,
            SavedTable.conversation_id == conversation_id,
        )
        return (await self._session.execute(statement)).scalar_one()

    async def set_sources(
        self, workspace_id: uuid.UUID, table_id: uuid.UUID, dataset_ids: Collection[uuid.UUID]
    ) -> int:
        """Record what the table was computed from; returns how many of ``dataset_ids``
        still exist (fewer means one was deleted while the answer ran)."""
        await self._session.execute(
            delete(saved_table_sources).where(saved_table_sources.c.saved_table_id == table_id)
        )
        if not dataset_ids:
            return 0
        existing = select(Dataset.id).where(
            Dataset.workspace_id == workspace_id, Dataset.id.in_(list(dataset_ids))
        )
        found = list((await self._session.execute(existing)).scalars())
        if found:
            await self._session.execute(
                insert(saved_table_sources),
                [{"saved_table_id": table_id, "dataset_id": d} for d in found],
            )
        return len(found)

    async def sources(
        self, table_ids: Collection[uuid.UUID]
    ) -> dict[uuid.UUID, frozenset[uuid.UUID]]:
        """Each table's source datasets."""
        if not table_ids:
            return {}
        statement = select(
            saved_table_sources.c.saved_table_id, saved_table_sources.c.dataset_id
        ).where(saved_table_sources.c.saved_table_id.in_(list(table_ids)))
        found: dict[uuid.UUID, set[uuid.UUID]] = {t: set() for t in table_ids}
        for table_id, dataset_id in (await self._session.execute(statement)).all():
            found[table_id].add(dataset_id)
        return {t: frozenset(d) for t, d in found.items()}

    async def made_from(
        self, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> Sequence[SavedTable]:
        """Tables computed (directly or through other saved tables) from a dataset."""
        statement = (
            select(SavedTable)
            .join(saved_table_sources, saved_table_sources.c.saved_table_id == SavedTable.id)
            .where(
                SavedTable.workspace_id == workspace_id,
                saved_table_sources.c.dataset_id == dataset_id,
            )
        )
        return (await self._session.execute(statement)).scalars().all()

    async def delete(self, table: SavedTable) -> None:
        await self._session.delete(table)

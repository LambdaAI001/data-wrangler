"""Dataset persistence. Every query is scoped to a workspace."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Dataset, DatasetStatus
from app.repositories.saved_tables import SavedTableRepository


class DatasetRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, dataset: Dataset) -> None:
        self._session.add(dataset)

    async def flush(self) -> None:
        await self._session.flush()

    async def get(self, workspace_id: uuid.UUID, dataset_id: uuid.UUID) -> Dataset | None:
        statement = select(Dataset).where(
            Dataset.workspace_id == workspace_id, Dataset.id == dataset_id
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def list(
        self,
        workspace_id: uuid.UUID,
        *,
        limit: int,
        offset: int,
        status: DatasetStatus | None = None,
        ids: Sequence[uuid.UUID] | None = None,
    ) -> Sequence[Dataset]:
        statement = select(Dataset).where(Dataset.workspace_id == workspace_id)
        if status is not None:
            statement = statement.where(Dataset.status == status)
        if ids is not None:
            statement = statement.where(Dataset.id.in_(ids))
        statement = (
            statement.order_by(Dataset.created_at.desc(), Dataset.id).limit(limit).offset(offset)
        )
        return (await self._session.execute(statement)).scalars().all()

    async def count(self, workspace_id: uuid.UUID) -> int:
        statement = select(func.count()).where(Dataset.workspace_id == workspace_id)
        return (await self._session.execute(statement)).scalar_one()

    async def count_sharing_original(self, workspace_id: uuid.UUID, original_key: str) -> int:
        """How many datasets (e.g. sibling Excel sheets) still use this original file."""
        statement = select(func.count()).where(
            Dataset.workspace_id == workspace_id, Dataset.original_storage_key == original_key
        )
        return (await self._session.execute(statement)).scalar_one()

    async def delete(self, dataset: Dataset) -> None:
        await self._session.delete(dataset)

    async def delete_saved_tables_from(
        self, workspace_id: uuid.UUID, dataset_id: uuid.UUID
    ) -> Sequence[str]:
        """Delete the saved tables computed from a dataset; returns their object keys."""
        tables = SavedTableRepository(self._session)
        made = list(await tables.made_from(workspace_id, dataset_id))
        for table in made:
            await tables.delete(table)
        return [table.parquet_storage_key for table in made]

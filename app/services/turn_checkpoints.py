"""An answer's checkpoint, kept in Postgres: one row per question, replaced each step."""

import uuid

from sqlalchemy import delete, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.checkpoint import Checkpoint
from app.db.models import TurnCheckpoint


class TurnCheckpoints:
    """The checkpoint store for the answer to one question (app.agent.checkpoint)."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        workspace_id: uuid.UUID,
        user_message_id: uuid.UUID,
    ) -> None:
        self._session_factory = session_factory
        self._workspace_id = workspace_id
        self._user_message_id = user_message_id

    async def load(self) -> Checkpoint | None:
        async with self._session_factory() as session:
            row = await session.get(TurnCheckpoint, self._user_message_id)
            return Checkpoint.from_json(row.state) if row is not None else None

    async def save(self, checkpoint: Checkpoint) -> None:
        statement = insert(TurnCheckpoint).values(
            user_message_id=self._user_message_id,
            workspace_id=self._workspace_id,
            state=checkpoint.to_json(),
        )
        statement = statement.on_conflict_do_update(
            index_elements=[TurnCheckpoint.user_message_id],
            set_={"state": statement.excluded.state, "updated_at": func.now()},
        )
        async with self._session_factory() as session:
            await session.execute(statement)
            await session.commit()


async def discard_checkpoint(session: AsyncSession, user_message_id: uuid.UUID) -> None:
    """Delete a question's checkpoint, in the caller's transaction (the answer's save)."""
    await session.execute(
        delete(TurnCheckpoint).where(TurnCheckpoint.user_message_id == user_message_id)
    )

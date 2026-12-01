"""User and workspace-membership persistence."""

import uuid
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User, Workspace, WorkspaceMembership, WorkspaceRole


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, user: User) -> None:
        self._session.add(user)

    async def get(self, user_id: uuid.UUID) -> User | None:
        return await self._session.get(User, user_id)

    async def get_by_identity(self, issuer: str, subject: str) -> User | None:
        statement = select(User).where(User.issuer == issuer, User.subject == subject)
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def get_by_email(self, email: str) -> User | None:
        statement = select(User).where(func.lower(User.email) == email.strip().lower())
        # Emails are not guaranteed unique across issuers; refuse to guess.
        rows = (await self._session.execute(statement.limit(2))).scalars().all()
        return rows[0] if len(rows) == 1 else None


class MembershipRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def add(self, membership: WorkspaceMembership) -> None:
        self._session.add(membership)

    async def get(self, workspace_id: uuid.UUID, user_id: uuid.UUID) -> WorkspaceMembership | None:
        statement = select(WorkspaceMembership).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.user_id == user_id,
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def workspaces_of(self, user_id: uuid.UUID) -> Sequence[tuple[Workspace, WorkspaceRole]]:
        statement = (
            select(Workspace, WorkspaceMembership.role)
            .join(WorkspaceMembership, WorkspaceMembership.workspace_id == Workspace.id)
            .where(WorkspaceMembership.user_id == user_id)
            .order_by(Workspace.created_at, Workspace.id)
        )
        return [(row[0], row[1]) for row in (await self._session.execute(statement)).all()]

    async def members_of(
        self, workspace_id: uuid.UUID
    ) -> Sequence[tuple[User, WorkspaceMembership]]:
        statement = (
            select(User, WorkspaceMembership)
            .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
            .where(WorkspaceMembership.workspace_id == workspace_id)
            .order_by(WorkspaceMembership.created_at, User.id)
        )
        return [(row[0], row[1]) for row in (await self._session.execute(statement)).all()]

    async def count_owners(self, workspace_id: uuid.UUID) -> int:
        statement = select(func.count()).where(
            WorkspaceMembership.workspace_id == workspace_id,
            WorkspaceMembership.role == WorkspaceRole.OWNER,
        )
        return (await self._session.execute(statement)).scalar_one()

    async def delete(self, membership: WorkspaceMembership) -> None:
        await self._session.delete(membership)

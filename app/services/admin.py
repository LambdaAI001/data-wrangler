"""Platform administration: every workspace and user, and usage across the platform."""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import BadRequestError, NotFoundError
from app.db.models import (
    Dataset,
    Message,
    MessageRole,
    User,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)
from app.services.audit import AuditLog


@dataclass(frozen=True, slots=True)
class WorkspaceSummary:
    id: uuid.UUID
    name: str
    created_at: datetime
    members: int
    datasets: int
    monthly_token_budget: int | None
    tokens_this_month: int
    # The first owner's email: tells apart workspaces that share a name.
    owner_email: str | None = None


@dataclass(frozen=True, slots=True)
class UserSummary:
    id: uuid.UUID
    email: str | None
    name: str | None
    created_at: datetime
    workspaces: int


@dataclass(frozen=True, slots=True)
class PlatformUsageRow:
    key: str | None
    answers: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal | None


class AdminService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def workspaces(
        self,
        *,
        limit: int,
        offset: int,
        search: str | None,
        workspace_id: uuid.UUID | None = None,
    ) -> tuple[list[WorkspaceSummary], int]:
        month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        members = (
            select(func.count())
            .where(WorkspaceMembership.workspace_id == Workspace.id)
            .scalar_subquery()
        )
        datasets = (
            select(func.count()).where(Dataset.workspace_id == Workspace.id).scalar_subquery()
        )
        tokens = (
            select(
                func.coalesce(
                    func.sum(
                        func.coalesce(Message.prompt_tokens, 0)
                        + func.coalesce(Message.completion_tokens, 0)
                    ),
                    0,
                )
            )
            .where(
                Message.workspace_id == Workspace.id,
                Message.role == MessageRole.ASSISTANT,
                Message.created_at >= month_start,
            )
            .scalar_subquery()
        )
        owner_email = (
            select(User.email)
            .join(WorkspaceMembership, WorkspaceMembership.user_id == User.id)
            .where(
                WorkspaceMembership.workspace_id == Workspace.id,
                WorkspaceMembership.role == WorkspaceRole.OWNER,
            )
            .order_by(WorkspaceMembership.created_at, WorkspaceMembership.id)
            .limit(1)
            .scalar_subquery()
        )
        filters: list[ColumnElement[bool]] = (
            [Workspace.name.ilike(f"%{search}%") | owner_email.ilike(f"%{search}%")]
            if search
            else []
        )
        if workspace_id is not None:
            filters.append(Workspace.id == workspace_id)
        statement = (
            select(Workspace, members, datasets, tokens, owner_email)
            .where(*filters)
            .order_by(Workspace.created_at.desc(), Workspace.id)
            .limit(limit)
            .offset(offset)
        )
        rows = [
            WorkspaceSummary(
                id=w.id,
                name=w.name,
                created_at=w.created_at,
                members=int(m),
                datasets=int(d),
                monthly_token_budget=w.monthly_token_budget,
                tokens_this_month=int(t),
                owner_email=o,
            )
            for w, m, d, t, o in (await self._session.execute(statement)).all()
        ]
        total = await self._session.scalar(
            select(func.count()).select_from(Workspace).where(*filters)
        )
        return rows, int(total or 0)

    async def users(
        self, *, limit: int, offset: int, search: str | None
    ) -> tuple[list[UserSummary], int]:
        workspaces = (
            select(func.count()).where(WorkspaceMembership.user_id == User.id).scalar_subquery()
        )
        filters = (
            [(User.email.ilike(f"%{search}%")) | (User.display_name.ilike(f"%{search}%"))]
            if search
            else []
        )
        statement = (
            select(User, workspaces)
            .where(*filters)
            .order_by(User.created_at.desc(), User.id)
            .limit(limit)
            .offset(offset)
        )
        rows = [
            UserSummary(u.id, u.email, u.display_name, u.created_at, int(n))
            for u, n in (await self._session.execute(statement)).all()
        ]
        total = await self._session.scalar(select(func.count()).select_from(User).where(*filters))
        return rows, int(total or 0)

    async def usage(self, start: date, end: date, group_by: str) -> list[PlatformUsageRow]:
        """Answers, tokens and cost across all workspaces, by workspace, model or day."""
        if end < start or (end - start).days > 366:
            raise BadRequestError("Use a date range of at most one year, start before end.")
        key = {
            "workspace": Message.workspace_id,
            "model": Message.model,
            "day": cast(func.timezone("UTC", Message.created_at), Date),
        }[group_by]
        statement = (
            select(
                key,
                func.count(),
                func.coalesce(func.sum(Message.prompt_tokens), 0),
                func.coalesce(func.sum(Message.completion_tokens), 0),
                func.sum(Message.cost_usd),
            )
            .where(
                Message.role == MessageRole.ASSISTANT,
                Message.error_message.is_(None),
                Message.created_at >= datetime(start.year, start.month, start.day, tzinfo=UTC),
                Message.created_at
                < datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=1),
            )
            .group_by(key)
            .order_by(key)
        )
        return [
            PlatformUsageRow(
                key=None if k is None else str(k),
                answers=int(n),
                prompt_tokens=int(p or 0),
                completion_tokens=int(c or 0),
                cost_usd=cost,
            )
            for k, n, p, c, cost in (await self._session.execute(statement)).all()
        ]

    async def set_budget(
        self, admin: User, workspace_id: uuid.UUID, budget: int | None
    ) -> Workspace:
        workspace = await self._session.get(Workspace, workspace_id)
        if workspace is None:
            raise NotFoundError("Workspace not found.")
        AuditLog(self._session).record(
            workspace_id=workspace.id,
            actor_id=admin.id,
            action="workspace.updated",
            resource_type="workspace",
            resource_id=workspace.id,
            details={
                "monthly_token_budget": {"from": workspace.monthly_token_budget, "to": budget},
                "by": "platform_admin",
            },
        )
        workspace.monthly_token_budget = budget
        await self._session.commit()
        return workspace

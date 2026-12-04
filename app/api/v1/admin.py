"""Platform admin API: needs the Keycloak realm role named by auth_platform_admin_role."""

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from app.api.deps import DbSession, PlatformAdmin, require_platform_admin
from app.services.admin import AdminService

# Every route here requires the role; enforced on the router so none can miss it.
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_platform_admin)])


class AdminWorkspace(BaseModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    members: int
    datasets: int
    monthly_token_budget: int | None
    tokens_this_month: int
    owner_email: str | None = None


class AdminWorkspaceList(BaseModel):
    items: list[AdminWorkspace]
    total: int


class AdminUser(BaseModel):
    id: uuid.UUID
    email: str | None
    name: str | None
    created_at: datetime
    workspaces: int


class AdminUserList(BaseModel):
    items: list[AdminUser]
    total: int


class PlatformUsage(BaseModel):
    key: str | None
    answers: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal | None


class BudgetUpdate(BaseModel):
    monthly_token_budget: int | None = Field(ge=0)


@router.get("/workspaces", response_model=AdminWorkspaceList)
async def list_workspaces(
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> AdminWorkspaceList:
    rows, total = await AdminService(session).workspaces(limit=limit, offset=offset, search=search)
    return AdminWorkspaceList(
        items=[AdminWorkspace.model_validate(r, from_attributes=True) for r in rows], total=total
    )


@router.get("/users", response_model=AdminUserList)
async def list_users(
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    search: Annotated[str | None, Query(max_length=100)] = None,
) -> AdminUserList:
    rows, total = await AdminService(session).users(limit=limit, offset=offset, search=search)
    return AdminUserList(
        items=[AdminUser.model_validate(r, from_attributes=True) for r in rows], total=total
    )


@router.get("/usage", response_model=list[PlatformUsage])
async def platform_usage(
    session: DbSession,
    start: date | None = None,
    end: date | None = None,
    group_by: Literal["workspace", "model", "day"] = "workspace",
) -> list[PlatformUsage]:
    """Answers, tokens and estimated cost across all workspaces (default: this month)."""
    today = datetime.now(UTC).date()
    rows = await AdminService(session).usage(start or today.replace(day=1), end or today, group_by)
    return [PlatformUsage.model_validate(r, from_attributes=True) for r in rows]


@router.put("/workspaces/{workspace_id}/budget", response_model=AdminWorkspace)
async def set_workspace_budget(
    workspace_id: uuid.UUID, payload: BudgetUpdate, admin: PlatformAdmin, session: DbSession
) -> AdminWorkspace:
    """Set (or clear, with null) any workspace's monthly token budget."""
    service = AdminService(session)
    await service.set_budget(admin, workspace_id, payload.monthly_token_budget)
    [summary], _ = await service.workspaces(
        limit=1, offset=0, search=None, workspace_id=workspace_id
    )
    return AdminWorkspace.model_validate(summary, from_attributes=True)

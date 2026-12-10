"""The signed-in user, their workspaces, and workspace membership."""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, WorkspaceServiceDep
from app.db.models import Workspace, WorkspaceRole
from app.schemas.workspaces import (
    AuditEventRead,
    MemberCreate,
    MemberRead,
    MemberUpdate,
    MeRead,
    UsageReportRead,
    UsageRowRead,
    WorkspaceCreate,
    WorkspaceRead,
    WorkspaceUpdate,
)
from app.services.audit import AuditLog
from app.services.usage import GroupBy, UsageService
from app.services.workspaces import Member

router = APIRouter(tags=["workspaces"])


@router.get("/me", response_model=MeRead)
async def get_me(user: CurrentUser, service: WorkspaceServiceDep) -> MeRead:
    """The signed-in user and every workspace they belong to, with their role in each."""
    workspaces = await service.list_for(user)
    return MeRead(
        id=user.id,
        email=user.email,
        name=user.display_name,
        workspaces=[_workspace(w, role) for w, role in workspaces],
    )


@router.get("/workspaces", response_model=list[WorkspaceRead])
async def list_workspaces(user: CurrentUser, service: WorkspaceServiceDep) -> list[WorkspaceRead]:
    return [_workspace(w, role) for w, role in await service.list_for(user)]


@router.post("/workspaces", status_code=status.HTTP_201_CREATED, response_model=WorkspaceRead)
async def create_workspace(
    payload: WorkspaceCreate, user: CurrentUser, service: WorkspaceServiceDep
) -> WorkspaceRead:
    """Create a workspace; the caller becomes its owner."""
    workspace = await service.create(user, payload.name)
    return _workspace(workspace, WorkspaceRole.OWNER)


@router.patch("/workspaces/{workspace_id}", response_model=WorkspaceRead)
async def update_workspace(
    workspace_id: uuid.UUID,
    payload: WorkspaceUpdate,
    user: CurrentUser,
    service: WorkspaceServiceDep,
    session: DbSession,
) -> WorkspaceRead:
    """Rename the workspace, set its monthly token budget, or set the smallest group of
    people whose figures Bella may see (``min_group_size``). Owners only."""
    context = await service.context_for(user, workspace_id)
    workspace = await UsageService(session).update_workspace(
        context,
        name=payload.name,
        budget=payload.monthly_token_budget,
        set_budget="monthly_token_budget" in payload.model_fields_set,
        min_group_size=payload.min_group_size,
        set_min_group_size="min_group_size" in payload.model_fields_set,
    )
    return _workspace(workspace, context.role)


@router.get("/workspaces/{workspace_id}/usage", response_model=UsageReportRead)
async def get_usage(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    service: WorkspaceServiceDep,
    session: DbSession,
    start: Annotated[
        date | None, Query(description="First day (UTC). Default: month start.")
    ] = None,
    end: Annotated[
        date | None, Query(description="Last day, inclusive (UTC). Default: today.")
    ] = None,
    group_by: GroupBy = GroupBy.DAY,
) -> UsageReportRead:
    """Token usage and estimated cost of answers, grouped by day, user or model.
    Owners and admins only."""
    context = await service.context_for(user, workspace_id)
    today = datetime.now(UTC).date()
    report = await UsageService(session).report(
        context, start or today.replace(day=1), end or today, group_by
    )
    return UsageReportRead(
        start=report.start,
        end=report.end,
        group_by=group_by.value,
        total=UsageRowRead.model_validate(report.total, from_attributes=True),
        groups=[UsageRowRead.model_validate(g, from_attributes=True) for g in report.groups],
        monthly_token_budget=report.monthly_token_budget,
        used_this_month=report.used_this_month,
    )


@router.get("/workspaces/{workspace_id}/members", response_model=list[MemberRead])
async def list_members(
    workspace_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> list[MemberRead]:
    context = await service.context_for(user, workspace_id)
    return [_member(m) for m in await service.members(context)]


@router.post(
    "/workspaces/{workspace_id}/members",
    status_code=status.HTTP_201_CREATED,
    response_model=MemberRead,
)
async def add_member(
    workspace_id: uuid.UUID,
    payload: MemberCreate,
    user: CurrentUser,
    service: WorkspaceServiceDep,
) -> MemberRead:
    """Add an existing Bella user (they must have signed in once) by email."""
    context = await service.context_for(user, workspace_id)
    return _member(await service.add_member(context, payload.email, payload.role))


@router.patch("/workspaces/{workspace_id}/members/{user_id}", response_model=MemberRead)
async def change_member_role(
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    payload: MemberUpdate,
    user: CurrentUser,
    service: WorkspaceServiceDep,
) -> MemberRead:
    context = await service.context_for(user, workspace_id)
    return _member(await service.change_role(context, user_id, payload.role))


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_member(
    workspace_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUser, service: WorkspaceServiceDep
) -> None:
    context = await service.context_for(user, workspace_id)
    await service.remove_member(context, user_id)


@router.get("/workspaces/{workspace_id}/audit-events", response_model=list[AuditEventRead])
async def list_audit_events(
    workspace_id: uuid.UUID,
    user: CurrentUser,
    service: WorkspaceServiceDep,
    session: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    before: Annotated[
        datetime | None, Query(description="Return events older than this (for paging).")
    ] = None,
    actor: Annotated[
        uuid.UUID | Literal["system"] | None,
        Query(description='Only events by this user id, or "system" for background events.'),
    ] = None,
    action: Annotated[
        str | None, Query(max_length=100, description='Only this action, e.g. "dataset.deleted".')
    ] = None,
    since: Annotated[
        datetime | None, Query(description="Only events at or after this time.")
    ] = None,
) -> list[AuditEventRead]:
    """Newest first. Owners and admins only. Filters combine; paging still uses ``before``."""
    context = await service.context_for(user, workspace_id)
    events = await AuditLog(session).list(
        context, limit=limit, before=before, actor=actor, action=action, since=since
    )
    return [AuditEventRead.model_validate(event) for event in events]


def _workspace(workspace: Workspace, role: WorkspaceRole) -> WorkspaceRead:
    return WorkspaceRead(
        id=workspace.id,
        name=workspace.name,
        role=role,
        monthly_token_budget=workspace.monthly_token_budget,
        min_group_size=workspace.min_group_size,
        created_at=workspace.created_at,
    )


def _member(member: Member) -> MemberRead:
    return MemberRead(
        user_id=member.user.id,
        email=member.user.email,
        name=member.user.display_name,
        role=member.membership.role,
        joined_at=member.membership.created_at,
    )

"""The signed-in user, their workspaces, and workspace membership."""

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import CurrentUser, DbSession, WorkspaceServiceDep
from app.db.models import Workspace, WorkspaceRole
from app.schemas.workspaces import (
    AuditEventRead,
    MemberCreate,
    MemberRead,
    MemberUpdate,
    MeRead,
    WorkspaceCreate,
    WorkspaceRead,
)
from app.services.audit import AuditLog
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
) -> list[AuditEventRead]:
    """Newest first. Owners and admins only."""
    context = await service.context_for(user, workspace_id)
    events = await AuditLog(session).list(context, limit=limit, before=before)
    return [AuditEventRead.model_validate(event) for event in events]


def _workspace(workspace: Workspace, role: WorkspaceRole) -> WorkspaceRead:
    return WorkspaceRead(
        id=workspace.id, name=workspace.name, role=role, created_at=workspace.created_at
    )


def _member(member: Member) -> MemberRead:
    return MemberRead(
        user_id=member.user.id,
        email=member.user.email,
        name=member.user.display_name,
        role=member.membership.role,
        joined_at=member.membership.created_at,
    )

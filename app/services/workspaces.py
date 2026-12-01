"""Workspaces and membership. ``WorkspaceContext`` lives in ``app.auth.context``."""

__all__ = ["Member", "WorkspaceContext", "WorkspaceService"]

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import WorkspaceContext
from app.auth.permissions import ROLE_RANK, Permission
from app.core.errors import BadRequestError, ConflictError, NotFoundError, PermissionDeniedError
from app.db.models import User, Workspace, WorkspaceMembership, WorkspaceRole
from app.repositories.users import MembershipRepository, UserRepository
from app.services.audit import AuditLog

logger = structlog.get_logger(__name__)

_NOT_FOUND = "Workspace not found."


@dataclass(frozen=True, slots=True)
class Member:
    user: User
    membership: WorkspaceMembership


class WorkspaceService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._memberships = MembershipRepository(session)
        self._audit = AuditLog(session)

    async def context(self, user: User, workspace_id: str | None) -> WorkspaceContext:
        """Resolve the workspace for a request.

        Without an explicit id, a user with exactly one workspace uses it. A workspace the
        user does not belong to is reported as not found, so ids cannot be probed.
        """
        if workspace_id is None:
            workspaces = await self._memberships.workspaces_of(user.id)
            if len(workspaces) != 1:
                raise BadRequestError("Select a workspace with the X-Workspace-ID header.")
            workspace, role = workspaces[0]
            return WorkspaceContext(id=workspace.id, user_id=user.id, role=role)
        try:
            wanted = uuid.UUID(workspace_id)
        except ValueError as exc:
            raise NotFoundError(_NOT_FOUND) from exc
        return await self.context_for(user, wanted)

    async def context_for(self, user: User, workspace_id: uuid.UUID) -> WorkspaceContext:
        membership = await self._memberships.get(workspace_id, user.id)
        if membership is None:
            raise NotFoundError(_NOT_FOUND)
        return WorkspaceContext(id=workspace_id, user_id=user.id, role=membership.role)

    async def list_for(self, user: User) -> Sequence[tuple[Workspace, WorkspaceRole]]:
        return await self._memberships.workspaces_of(user.id)

    async def create(self, user: User, name: str) -> Workspace:
        workspace = Workspace(name=name.strip()[:200])
        self._session.add(workspace)
        await self._session.flush()
        self._memberships.add(
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
            )
        )
        self._audit.record(
            workspace_id=workspace.id,
            actor_id=user.id,
            action="workspace.created",
            resource_type="workspace",
            resource_id=workspace.id,
            details={"name": workspace.name},
        )
        await self._session.commit()
        return workspace

    async def members(self, context: WorkspaceContext) -> list[Member]:
        context.require(Permission.MEMBERS_READ)
        return [Member(u, m) for u, m in await self._memberships.members_of(context.id)]

    async def add_member(
        self, context: WorkspaceContext, email: str, role: WorkspaceRole
    ) -> Member:
        context.require(Permission.MEMBERS_MANAGE)
        _check_can_grant(context, role)
        user = await self._users.get_by_email(email)
        if user is None:
            raise NotFoundError(
                "No Bella user has that email. They need to sign in to Bella once first."
            )
        membership = WorkspaceMembership(workspace_id=context.id, user_id=user.id, role=role)
        self._memberships.add(membership)
        self._audit.record_for(context, "member.added", "user", user.id, {"role": role.value})
        try:
            await self._session.commit()
        except IntegrityError as exc:
            await self._session.rollback()
            raise ConflictError("That user is already a member of this workspace.") from exc
        return Member(user, membership)

    async def change_role(
        self, context: WorkspaceContext, user_id: uuid.UUID, role: WorkspaceRole
    ) -> Member:
        context.require(Permission.MEMBERS_MANAGE)
        member = await self._member(context, user_id)
        _check_can_manage(context, member.membership)
        _check_can_grant(context, role)
        if member.membership.role is WorkspaceRole.OWNER and role is not WorkspaceRole.OWNER:
            await self._keep_an_owner(context)
        self._audit.record_for(
            context,
            "member.role_changed",
            "user",
            user_id,
            {"from": member.membership.role.value, "to": role.value},
        )
        member.membership.role = role
        await self._session.commit()
        return member

    async def remove_member(self, context: WorkspaceContext, user_id: uuid.UUID) -> None:
        context.require(Permission.MEMBERS_MANAGE)
        member = await self._member(context, user_id)
        _check_can_manage(context, member.membership)
        if member.membership.role is WorkspaceRole.OWNER:
            await self._keep_an_owner(context)
        self._audit.record_for(
            context, "member.removed", "user", user_id, {"role": member.membership.role.value}
        )
        await self._memberships.delete(member.membership)
        await self._session.commit()

    async def _member(self, context: WorkspaceContext, user_id: uuid.UUID) -> Member:
        membership = await self._memberships.get(context.id, user_id)
        user = await self._users.get(user_id) if membership else None
        if membership is None or user is None:
            raise NotFoundError("Member not found.")
        return Member(user, membership)

    async def _keep_an_owner(self, context: WorkspaceContext) -> None:
        if await self._memberships.count_owners(context.id) <= 1:
            raise ConflictError("A workspace must keep at least one owner.")


def _check_can_grant(context: WorkspaceContext, role: WorkspaceRole) -> None:
    """Owners may grant any role; others only roles below their own."""
    if context.role is WorkspaceRole.OWNER:
        return
    if ROLE_RANK[role] >= ROLE_RANK[context.role]:
        raise PermissionDeniedError(f"Your role cannot grant the '{role.value}' role.")


def _check_can_manage(context: WorkspaceContext, target: WorkspaceMembership) -> None:
    """Owners may manage anyone; others only members ranked below them."""
    if context.role is WorkspaceRole.OWNER:
        return
    if ROLE_RANK[target.role] >= ROLE_RANK[context.role]:
        raise PermissionDeniedError("Your role cannot change this member.")

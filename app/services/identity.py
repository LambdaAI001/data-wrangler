"""Turning a verified token into a Bella user, creating one on first login."""

import structlog
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.tokens import Principal
from app.db.models import User, Workspace, WorkspaceMembership, WorkspaceRole
from app.repositories.users import MembershipRepository, UserRepository
from app.services.audit import AuditLog

logger = structlog.get_logger(__name__)


class IdentityService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._memberships = MembershipRepository(session)

    async def resolve(self, principal: Principal) -> User:
        """Return the user for ``principal``.

        On first login the user is created together with a personal workspace they own.
        Email and name follow the identity provider when they change.
        """
        user = await self._users.get_by_identity(principal.issuer, principal.subject)
        if user is None:
            return await self._provision(principal)
        if (user.email, user.display_name) != (principal.email, principal.name):
            user.email, user.display_name = principal.email, principal.name
            await self._session.commit()
        return user

    async def _provision(self, principal: Principal) -> User:
        user = User(
            issuer=principal.issuer,
            subject=principal.subject,
            email=principal.email,
            display_name=principal.name,
        )
        self._users.add(user)
        workspace = Workspace(name=_personal_workspace_name(principal))
        self._session.add(workspace)
        await self._session.flush()
        self._memberships.add(
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER
            )
        )
        AuditLog(self._session).record(
            workspace_id=workspace.id,
            actor_id=user.id,
            action="user.provisioned",
            resource_type="user",
            resource_id=user.id,
            details={"personal_workspace_id": str(workspace.id)},
        )
        try:
            await self._session.commit()
        except IntegrityError:
            # Two first requests raced; the other one created the user.
            await self._session.rollback()
            existing = await self._users.get_by_identity(principal.issuer, principal.subject)
            if existing is None:
                raise
            return existing
        logger.info("user_provisioned", user_id=str(user.id), workspace_id=str(workspace.id))
        return user


def _personal_workspace_name(principal: Principal) -> str:
    who = principal.name or (principal.email or "").split("@")[0] or "My"
    return f"{who}'s workspace"[:200]

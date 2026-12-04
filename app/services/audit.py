"""Recording and reading the audit trail."""

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import WorkspaceContext
from app.auth.permissions import Permission
from app.core.middleware import current_request_meta
from app.db.models import AuditEvent


class AuditTrail(Protocol):
    def record(
        self,
        *,
        workspace_id: uuid.UUID | None,
        actor_id: uuid.UUID | None,
        action: str,
        resource_type: str,
        resource_id: object = None,
        details: dict[str, Any] | None = None,
    ) -> None: ...


class AuditLog:
    """Adds events to the caller's session, so they commit (or roll back) with the change
    they describe. Never put message content or data values in ``details``."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def record(
        self,
        *,
        workspace_id: uuid.UUID | None,
        actor_id: uuid.UUID | None,
        action: str,
        resource_type: str,
        resource_id: object = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        meta = current_request_meta()
        self._session.add(
            AuditEvent(
                workspace_id=workspace_id,
                actor_id=actor_id,
                action=action,
                resource_type=resource_type,
                resource_id=None if resource_id is None else str(resource_id),
                request_id=meta.request_id,
                ip_address=meta.ip_address,
                user_agent=meta.user_agent,
                details=details or {},
            )
        )

    def record_for(
        self,
        context: WorkspaceContext,
        action: str,
        resource_type: str,
        resource_id: object = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.record(
            workspace_id=context.id,
            actor_id=context.user_id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            details=details,
        )

    async def list(
        self,
        context: WorkspaceContext,
        *,
        limit: int,
        before: datetime | None,
        actor: uuid.UUID | Literal["system"] | None = None,
        action: str | None = None,
        since: datetime | None = None,
    ) -> Sequence[AuditEvent]:
        """Newest first; pass the last event's ``created_at`` as ``before`` for the next page.

        ``actor="system"`` matches events with no actor (background work).
        """
        context.require(Permission.AUDIT_READ)
        statement = select(AuditEvent).where(AuditEvent.workspace_id == context.id)
        if before is not None:
            statement = statement.where(AuditEvent.created_at < before)
        if since is not None:
            statement = statement.where(AuditEvent.created_at >= since)
        if actor == "system":
            statement = statement.where(AuditEvent.actor_id.is_(None))
        elif actor is not None:
            statement = statement.where(AuditEvent.actor_id == actor)
        if action is not None:
            statement = statement.where(AuditEvent.action == action)
        statement = statement.order_by(AuditEvent.created_at.desc(), AuditEvent.id).limit(limit)
        return (await self._session.execute(statement)).scalars().all()

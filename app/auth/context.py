"""The per-request workspace context: who is acting, where, with which role."""

import uuid
from dataclasses import dataclass

from app.auth.permissions import Permission, has_permission
from app.core.errors import PermissionDeniedError
from app.db.models import WorkspaceRole


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    """Who is acting, in which workspace, with which role. Every service call takes one."""

    id: uuid.UUID
    user_id: uuid.UUID
    role: WorkspaceRole

    def can(self, permission: Permission) -> bool:
        return has_permission(self.role, permission)

    def require(self, permission: Permission) -> None:
        if not self.can(permission):
            raise PermissionDeniedError(
                "Your role in this workspace does not allow this action.",
                details={"required": permission.value, "role": self.role.value},
            )

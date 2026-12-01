"""What each workspace role may do. The single source of truth for authorization."""

import enum

from app.db.models import WorkspaceRole


class Permission(enum.StrEnum):
    DATASETS_READ = "datasets:read"
    DATASETS_WRITE = "datasets:write"
    CONVERSATIONS_USE = "conversations:use"
    CONVERSATIONS_READ_ALL = "conversations:read_all"
    MEMBERS_READ = "members:read"
    MEMBERS_MANAGE = "members:manage"
    AUDIT_READ = "audit:read"


_VIEWER = frozenset(
    {Permission.DATASETS_READ, Permission.CONVERSATIONS_USE, Permission.MEMBERS_READ}
)
_MEMBER = _VIEWER | {Permission.DATASETS_WRITE}
_ADMIN = _MEMBER | {
    Permission.CONVERSATIONS_READ_ALL,
    Permission.MEMBERS_MANAGE,
    Permission.AUDIT_READ,
}

ROLE_PERMISSIONS: dict[WorkspaceRole, frozenset[Permission]] = {
    # Viewers cannot change shared data, but can ask questions: their conversations
    # are private to them and only read datasets.
    WorkspaceRole.VIEWER: _VIEWER,
    WorkspaceRole.MEMBER: _MEMBER,
    WorkspaceRole.ADMIN: _ADMIN,
    # Owners differ from admins in who they may manage (see the membership rules).
    WorkspaceRole.OWNER: _ADMIN,
}

ROLE_RANK = {role: rank for rank, role in enumerate(WorkspaceRole)}


def has_permission(role: WorkspaceRole, permission: Permission) -> bool:
    return permission in ROLE_PERMISSIONS[role]

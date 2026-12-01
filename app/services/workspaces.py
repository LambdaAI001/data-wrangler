"""Workspace resolution.

Until Phase 2 every request runs in one fixed development workspace. This module is the
only place that knows that; Phase 2 swaps it for the authenticated user's workspace.
"""

import uuid
from dataclasses import dataclass
from typing import Protocol

import structlog

from app.core.config import Settings
from app.core.errors import ServiceUnavailableError
from app.db.models import Workspace

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class WorkspaceContext:
    """The workspace a request acts in. Every tenant-owned query filters on ``id``."""

    id: uuid.UUID


class WorkspaceLookup(Protocol):
    async def get(self, workspace_id: uuid.UUID) -> Workspace | None: ...


async def resolve_dev_workspace(
    repository: WorkspaceLookup, settings: Settings
) -> WorkspaceContext:
    """Return the seeded development workspace.

    Refuses to run in production: a shared workspace there would put every caller's data
    in one tenant.
    """
    if settings.is_production:
        logger.error("dev_workspace_used_in_production")
        raise ServiceUnavailableError("No workspace is available for this request.")
    workspace = await repository.get(settings.dev_workspace_id)
    if workspace is None:
        logger.error("dev_workspace_missing", hint="run: python -m app.seed")
        raise ServiceUnavailableError("No workspace is available for this request.")
    return WorkspaceContext(id=workspace.id)

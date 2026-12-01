"""The development-workspace resolver that stands in for authentication until Phase 2."""

import uuid

import pytest

from app.core.config import Environment, Settings
from app.core.errors import ServiceUnavailableError
from app.db.models import Workspace
from app.services.workspaces import resolve_dev_workspace

pytestmark = pytest.mark.anyio


class FakeWorkspaces:
    def __init__(self, *workspaces: Workspace) -> None:
        self._by_id = {workspace.id: workspace for workspace in workspaces}

    async def get(self, workspace_id: uuid.UUID) -> Workspace | None:
        return self._by_id.get(workspace_id)


async def test_returns_seeded_dev_workspace(settings: Settings) -> None:
    repository = FakeWorkspaces(Workspace(id=settings.dev_workspace_id, name="Dev"))

    context = await resolve_dev_workspace(repository, settings)

    assert context.id == settings.dev_workspace_id


async def test_missing_dev_workspace_is_service_unavailable(settings: Settings) -> None:
    with pytest.raises(ServiceUnavailableError):
        await resolve_dev_workspace(FakeWorkspaces(), settings)


async def test_refuses_dev_workspace_in_production(settings: Settings) -> None:
    production = settings.model_copy(update={"environment": Environment.PRODUCTION})
    repository = FakeWorkspaces(Workspace(id=settings.dev_workspace_id, name="Dev"))

    with pytest.raises(ServiceUnavailableError):
        await resolve_dev_workspace(repository, production)

"""FastAPI dependencies shared across routers."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.infra.storage import ObjectStore
from app.repositories.datasets import DatasetRepository
from app.repositories.workspaces import WorkspaceRepository
from app.services.datasets import DatasetService
from app.services.health import HealthChecker, check_database, check_redis
from app.services.workspaces import WorkspaceContext, resolve_dev_workspace


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with factory() as session:
        yield session


def get_health_checker(request: Request) -> HealthChecker:
    state = request.app.state
    return HealthChecker(
        {
            "database": partial(check_database, state.engine),
            "redis": partial(check_redis, state.redis),
            "storage": state.storage.ping,
        },
        timeout_s=state.settings.health_check_timeout_s,
    )


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
HealthCheckerDep = Annotated[HealthChecker, Depends(get_health_checker)]


async def get_current_workspace(session: DbSession, settings: SettingsDep) -> WorkspaceContext:
    """The workspace this request acts in.

    Phase 1: the fixed development workspace. Phase 2 replaces only this function with
    one that reads the authenticated user's workspace from their token.
    """
    return await resolve_dev_workspace(WorkspaceRepository(session), settings)


CurrentWorkspace = Annotated[WorkspaceContext, Depends(get_current_workspace)]


def get_storage(request: Request) -> ObjectStore:
    return cast(ObjectStore, request.app.state.storage)


StorageDep = Annotated[ObjectStore, Depends(get_storage)]


def get_dataset_service(
    session: DbSession, storage: StorageDep, settings: SettingsDep
) -> DatasetService:
    return DatasetService(DatasetRepository(session), storage, session, settings)


DatasetServiceDep = Annotated[DatasetService, Depends(get_dataset_service)]

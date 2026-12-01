"""FastAPI dependencies shared across routers."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, cast

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.services.health import HealthChecker, check_database, check_redis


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

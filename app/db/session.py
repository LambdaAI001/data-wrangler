"""Async database engine and session factory."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.core.config import Settings


def create_engine(settings: Settings) -> AsyncEngine:
    return create_async_engine(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_pre_ping=True,
    )


def create_migration_engine(settings: Settings) -> AsyncEngine:
    """Engine for Alembic: no pooling, since migrations run once and exit.

    The URL is passed straight to SQLAlchemy rather than through alembic.ini, so it must
    not be configparser-escaped (``%`` stays ``%``).
    """
    return create_async_engine(settings.database_url.get_secret_value(), poolclass=NullPool)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)

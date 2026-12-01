"""Fixtures for tests against real Postgres and MinIO.

Start the services first: ``docker compose up -d postgres minio``. Each run recreates a
dedicated ``bella_test`` database and migrates it with Alembic, so the migrations are
exercised too. Each test runs inside a transaction that is rolled back afterwards.
"""

import asyncio
import os
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_current_workspace, get_db_session
from app.core.config import Environment, Settings, get_settings
from app.db.models import Workspace
from app.infra.storage import ObjectStorage, create_object_storage
from app.main import create_app
from app.services.workspaces import WorkspaceContext

TEST_DATABASE_URL = os.environ.get(
    "BELLA_TEST_DATABASE_URL", "postgresql+asyncpg://bella:bella@localhost:5432/bella_test"
)


@pytest.fixture(scope="session")
def integration_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        log_json=False,
        database_url=SecretStr(TEST_DATABASE_URL),
        redis_url=SecretStr(os.environ.get("BELLA_TEST_REDIS_URL", "redis://localhost:6379/1")),
        storage_endpoint_url=os.environ.get(
            "BELLA_TEST_STORAGE_ENDPOINT_URL", "http://localhost:9000"
        ),
        storage_access_key=SecretStr(
            os.environ.get("BELLA_TEST_STORAGE_ACCESS_KEY", "bella-local")
        ),
        storage_secret_key=SecretStr(
            os.environ.get("BELLA_TEST_STORAGE_SECRET_KEY", "bella-local-secret")
        ),
        storage_bucket="bella-test",
    )


async def _recreate_database(url: str) -> None:
    target = make_url(url)
    admin = create_async_engine(
        target.set(database="postgres"), poolclass=NullPool, isolation_level="AUTOCOMMIT"
    )
    try:
        async with admin.connect() as connection:
            await connection.execute(
                text(f'DROP DATABASE IF EXISTS "{target.database}" WITH (FORCE)')
            )
            await connection.execute(text(f'CREATE DATABASE "{target.database}"'))
    finally:
        await admin.dispose()


@pytest.fixture(scope="session")
def migrated_database(integration_settings: Settings) -> str:
    """Create a fresh test database and run every migration against it."""
    url = integration_settings.database_url.get_secret_value()
    asyncio.run(_recreate_database(url))
    # migrations/env.py reads the URL from get_settings(), so point it at the test database.
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("BELLA_DATABASE_URL", url)
        get_settings.cache_clear()
        command.upgrade(Config("alembic.ini"), "head")
    get_settings.cache_clear()
    return url


@pytest.fixture
async def db_session(migrated_database: str) -> AsyncIterator[AsyncSession]:
    """A session whose commits only release a savepoint; everything is rolled back."""
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        session = AsyncSession(
            bind=connection, join_transaction_mode="create_savepoint", expire_on_commit=False
        )
        try:
            yield session
        finally:
            await session.close()
            await transaction.rollback()
    await engine.dispose()


@pytest.fixture
async def workspace(db_session: AsyncSession) -> Workspace:
    workspace = Workspace(name="Test workspace")
    db_session.add(workspace)
    await db_session.flush()
    return workspace


@pytest.fixture
async def storage(integration_settings: Settings) -> AsyncIterator[ObjectStorage]:
    async with create_object_storage(integration_settings) as object_storage:
        await object_storage.ensure_bucket()
        yield object_storage


@pytest.fixture
async def api_client(
    integration_settings: Settings,
    db_session: AsyncSession,
    storage: ObjectStorage,
    workspace: Workspace,
) -> AsyncIterator[AsyncClient]:
    """The real app, wired to the rolled-back test session, real MinIO and `workspace`."""
    app = create_app(integration_settings)
    app.state.storage = storage

    async def test_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = test_session
    app.dependency_overrides[get_current_workspace] = lambda: WorkspaceContext(id=workspace.id)
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client

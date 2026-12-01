"""Fixtures for tests against real Postgres and MinIO.

Start the services first: ``docker compose up -d postgres minio``. Each run recreates a
dedicated ``bella_test`` database and migrates it with Alembic, so the migrations are
exercised too. Each test runs inside a transaction that is rolled back afterwards.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import anyio
import pytest
from alembic import command
from alembic.config import Config
from haystack.components.generators.chat.types import ChatGenerator
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.service import AgentService
from app.api.deps import get_current_workspace, get_db_session
from app.core.config import Environment, Settings, get_settings
from app.db.models import Workspace
from app.db.session import create_session_factory
from app.executor import CodeExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.infra.storage import ObjectStorage, create_object_storage
from app.main import create_app
from app.services.artifacts import ArtifactService
from app.services.background import BackgroundTasks
from app.services.turns import TurnRunner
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


@dataclass
class LiveApp:
    """The app with real commits (agent runs use their own sessions), Postgres and MinIO.

    ``client(generator, executor)`` builds an HTTP client whose agent uses the given
    (scripted) chat generator, so the NVIDIA API is never called.
    """

    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    storage: ObjectStorage
    background: BackgroundTasks
    workspace_id: uuid.UUID

    @asynccontextmanager
    async def client(
        self, generator: ChatGenerator | None, executor: CodeExecutor | None = None
    ) -> AsyncIterator[AsyncClient]:
        app = create_app(self.settings)
        artifact_service = ArtifactService(self.session_factory, self.storage)
        agent = AgentService(
            self.settings,
            generator,
            executor or SubprocessExecutor(ExecutorLimits.from_settings(self.settings)),
            self.storage,
        )
        app.state.session_factory = self.session_factory
        app.state.storage = self.storage
        app.state.artifact_service = artifact_service
        app.state.turn_runner = TurnRunner(
            self.session_factory, agent, artifact_service, self.settings
        )
        app.state.background = self.background
        app.dependency_overrides[get_current_workspace] = lambda: WorkspaceContext(
            id=self.workspace_id
        )
        transport = ASGITransport(app=app, raise_app_exceptions=False)
        async with AsyncClient(transport=transport, base_url="http://test") as http_client:
            yield http_client


@pytest.fixture
async def live(
    integration_settings: Settings, migrated_database: str, storage: ObjectStorage
) -> AsyncIterator[LiveApp]:
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    session_factory = create_session_factory(engine)
    async with session_factory() as session:
        workspace = Workspace(name="Live workspace")
        session.add(workspace)
        await session.commit()
    try:
        async with anyio.create_task_group() as task_group:
            background = BackgroundTasks(task_group)
            yield LiveApp(integration_settings, session_factory, storage, background, workspace.id)
            await background.shutdown(grace_s=30)
    finally:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE workspaces CASCADE"))
        await engine.dispose()

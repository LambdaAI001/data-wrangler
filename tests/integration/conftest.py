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
from typing import cast

import anyio
import pytest
from alembic import command
from alembic.config import Config
from haystack.components.generators.chat.types import ChatGenerator
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.agent.follow_ups import FollowUpSuggester
from app.agent.service import AgentService
from app.api.deps import get_db_session
from app.auth.tokens import TokenVerifier
from app.core.config import Environment, Settings, get_settings
from app.db.models import User, Workspace, WorkspaceMembership, WorkspaceRole
from app.db.session import create_session_factory
from app.executor import CodeExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.infra.rate_limit import RateLimiter
from app.infra.storage import ObjectStorage, create_object_storage
from app.infra.turn_events import TurnEvents
from app.jobs.queue import JobQueue
from app.jobs.worker import Worker, WorkerConfig
from app.main import create_app
from app.services.artifacts import ArtifactService
from app.services.connections import IMPORT_JOB
from app.services.conversations import TURN_JOB
from app.services.dataset_import import DatasetImporter
from app.services.dataset_processing import DATASET_JOB, DatasetProcessor
from app.services.turns import TurnRunner
from tests.tokens import StaticKeys, make_token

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
async def user(
    db_session: AsyncSession, workspace: Workspace, integration_settings: Settings
) -> User:
    """The owner of `workspace`; `api_client` signs in as this user."""
    user = User(
        issuer=integration_settings.auth_issuer,
        subject=f"test-{uuid.uuid4()}",
        email="alice@example.com",
        display_name="Alice",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        WorkspaceMembership(workspace_id=workspace.id, user_id=user.id, role=WorkspaceRole.OWNER)
    )
    await db_session.flush()
    return user


def auth_headers(
    settings: Settings,
    user: User,
    workspace_id: uuid.UUID | None,
    roles: tuple[str, ...] = (),
) -> dict[str, str]:
    token = make_token(
        settings,
        subject=user.subject,
        email=user.email,
        name=user.display_name,
        realm_access={"roles": list(roles)} if roles else None,
    )
    headers = {"Authorization": f"Bearer {token}"}
    if workspace_id is not None:
        headers["X-Workspace-ID"] = str(workspace_id)
    return headers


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
    user: User,
) -> AsyncIterator[AsyncClient]:
    """The real app on the rolled-back test session and real MinIO, signed in as `user`
    (owner of `workspace`) with real token verification against a test key."""
    app = create_app(integration_settings)
    app.state.storage = storage
    app.state.token_verifier = TokenVerifier(StaticKeys(), integration_settings)

    async def test_session() -> AsyncIterator[AsyncSession]:
        yield db_session

    app.dependency_overrides[get_db_session] = test_session
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(
        transport=transport,
        base_url="http://test",
        headers=auth_headers(integration_settings, user, workspace.id),
    ) as client:
        yield client


LIVE_WORKSPACE = object()


@dataclass
class LiveApp:
    """The API with real commits, Postgres, MinIO and Redis, plus a real worker.

    ``client(generator, executor)`` builds an HTTP client and, for its duration, runs a
    worker answering turns with the given (scripted) chat generator, so the NVIDIA API is
    never called. Dataset jobs are run explicitly with ``run_jobs()``.
    """

    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    storage: ObjectStorage
    events: TurnEvents
    workspace_id: uuid.UUID
    owner: User

    async def run_jobs(self) -> int:
        """Run queued jobs with a real worker until none are due; returns how many ran."""
        processor = DatasetProcessor(self.session_factory, self.storage, self.settings)
        importer = DatasetImporter(self.session_factory, self.storage, self.settings)
        worker = Worker(
            JobQueue(self.session_factory),
            {DATASET_JOB: processor.handle, IMPORT_JOB: importer.handle},
            WorkerConfig(concurrency=1, retry_base_s=0),
        )
        ran = 0
        while await worker.run_once():
            ran += 1
        return ran

    async def add_user(self, role: WorkspaceRole | None, email: str = "bob@example.com") -> User:
        """A second user; with a role they join the live workspace, else only their own."""
        async with self.session_factory() as session:
            user = User(
                issuer=self.settings.auth_issuer,
                subject=f"test-{uuid.uuid4()}",
                email=email,
                display_name=email.split("@")[0],
            )
            session.add(user)
            await session.flush()
            if role is not None:
                session.add(
                    WorkspaceMembership(workspace_id=self.workspace_id, user_id=user.id, role=role)
                )
            await session.commit()
        return user

    @asynccontextmanager
    async def client(
        self,
        generator: ChatGenerator | None,
        executor: CodeExecutor | None = None,
        *,
        as_user: User | None = None,
        workspace_id: uuid.UUID | object | None = LIVE_WORKSPACE,
        rate_limiter: RateLimiter | None = None,
        roles: tuple[str, ...] = (),
        follow_ups: ChatGenerator | None = None,
    ) -> AsyncIterator[AsyncClient]:
        """``as_user`` need not exist yet (first login); ``workspace_id=None`` sends no
        X-Workspace-ID header."""
        settings = self.settings
        if generator is not None:  # the API only checks that a model is configured
            settings = settings.model_copy(update={"nvidia_api_key": SecretStr("test-key")})
        app = create_app(settings)
        artifact_service = ArtifactService(self.session_factory, self.storage)
        app.state.session_factory = self.session_factory
        app.state.storage = self.storage
        app.state.artifact_service = artifact_service
        app.state.turn_events = self.events
        app.state.token_verifier = TokenVerifier(StaticKeys(), settings)
        app.state.rate_limiter = rate_limiter

        agent = AgentService(
            settings,
            generator,
            executor or SubprocessExecutor(ExecutorLimits.from_settings(settings)),
            self.storage,
        )
        turns = TurnRunner(
            self.session_factory,
            agent,
            artifact_service,
            self.events,
            settings,
            FollowUpSuggester(follow_ups) if follow_ups is not None else None,
        )
        worker = Worker(
            JobQueue(self.session_factory),
            {TURN_JOB: turns.handle},
            WorkerConfig(concurrency=2, poll_interval_s=0.05, retry_base_s=0),
        )

        transport = ASGITransport(app=app, raise_app_exceptions=False)
        selected = self.workspace_id if workspace_id is LIVE_WORKSPACE else workspace_id
        headers = auth_headers(
            self.settings, as_user or self.owner, cast(uuid.UUID | None, selected), roles
        )
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(worker.run)
            async with AsyncClient(
                transport=transport, base_url="http://test", headers=headers
            ) as http_client:
                yield http_client
            worker.stop()


@pytest.fixture
async def live(
    integration_settings: Settings, migrated_database: str, storage: ObjectStorage
) -> AsyncIterator[LiveApp]:
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    session_factory = create_session_factory(engine)
    async with session_factory() as session:
        workspace = Workspace(name="Live workspace")
        owner = User(
            issuer=integration_settings.auth_issuer,
            subject=f"test-{uuid.uuid4()}",
            email="alice@example.com",
            display_name="Alice",
        )
        session.add_all([workspace, owner])
        await session.flush()
        session.add(
            WorkspaceMembership(
                workspace_id=workspace.id, user_id=owner.id, role=WorkspaceRole.OWNER
            )
        )
        await session.commit()
    redis = Redis.from_url(integration_settings.redis_url.get_secret_value(), decode_responses=True)
    # A unique prefix keeps runs apart without flushing the database.
    events = TurnEvents(redis, prefix=f"test:{uuid.uuid4()}", retention_s=300)
    try:
        yield LiveApp(integration_settings, session_factory, storage, events, workspace.id, owner)
    finally:
        await redis.aclose()
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE workspaces, users, jobs CASCADE"))
        await engine.dispose()

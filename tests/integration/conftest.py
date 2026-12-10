"""Fixtures for tests against real Postgres and MinIO.

Start the services first: ``docker compose up -d postgres minio``. Each run recreates a
dedicated ``bella_test`` database and migrates it with Alembic, so the migrations are
exercised too. Each test runs inside a transaction that is rolled back afterwards.
"""

import asyncio
import os
import uuid
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from redis.asyncio import Redis
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.api.deps import get_db_session
from app.auth.tokens import TokenVerifier
from app.core.config import Environment, Settings, get_settings
from app.db.models import User, Workspace, WorkspaceMembership, WorkspaceRole
from app.db.session import create_session_factory
from app.infra.storage import ObjectStorage, create_object_storage
from app.infra.turn_events import TurnEvents
from app.main import create_app
from app.privacy.detector import PiiDetector, build_detector
from tests.integration.live_app import LiveApp, auth_headers
from tests.tokens import StaticKeys

TEST_DATABASE_URL = os.environ.get(
    "BELLA_TEST_DATABASE_URL", "postgresql+asyncpg://bella:bella@localhost:5432/bella_test"
)


@pytest.fixture(scope="session")
def pii_detector(integration_settings: Settings) -> PiiDetector:
    """Loading spaCy takes seconds: once per test session."""
    return build_detector(
        integration_settings.privacy_spacy_model, integration_settings.privacy_score_threshold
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
        # Most tests use a handful of rows about people; test_small_groups_api turns it on.
        privacy_min_group_size=0,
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


@pytest.fixture
async def live(
    integration_settings: Settings,
    migrated_database: str,
    storage: ObjectStorage,
    pii_detector: PiiDetector,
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
        yield LiveApp(
            integration_settings,
            session_factory,
            storage,
            events,
            workspace.id,
            owner,
            pii_detector,
        )
    finally:
        await redis.aclose()
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE workspaces, users, jobs CASCADE"))
        await engine.dispose()

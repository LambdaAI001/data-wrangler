"""LiveApp: the API with real commits plus a real worker, for end-to-end tests."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import cast

import anyio
from haystack.components.generators.chat.types import ChatGenerator
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.follow_ups import FollowUpSuggester
from app.agent.service import AgentService
from app.auth.tokens import TokenVerifier
from app.core.config import Settings
from app.db.models import User, WorkspaceMembership, WorkspaceRole
from app.executor import CodeExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.infra.rate_limit import RateLimiter
from app.infra.storage import ObjectStorage
from app.infra.turn_events import TurnEvents
from app.jobs.queue import JobQueue
from app.jobs.worker import Worker, WorkerConfig
from app.main import create_app
from app.privacy.detector import PiiDetector
from app.services.artifacts import ArtifactService
from app.services.connections import IMPORT_JOB
from app.services.conversations import TURN_JOB
from app.services.dataset_import import DatasetImporter
from app.services.dataset_processing import DATASET_JOB, DatasetProcessor
from app.services.saved_tables import SavedTableStore
from app.services.turns import TurnRunner
from tests.tokens import StaticKeys, make_token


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
    detector: PiiDetector
    """The real Presidio detector: integration tests run with privacy masking on."""

    async def run_jobs(self) -> int:
        """Run queued jobs with a real worker until none are due; returns how many ran."""
        processor = DatasetProcessor(
            self.session_factory, self.storage, self.settings, self.detector
        )
        importer = DatasetImporter(self.session_factory, self.storage, self.settings, self.detector)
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
            detector=self.detector,
        )
        turns = TurnRunner(
            self.session_factory,
            agent,
            artifact_service,
            self.events,
            settings,
            FollowUpSuggester(follow_ups) if follow_ups is not None else None,
            tables=SavedTableStore(self.session_factory, self.storage, settings, self.detector),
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

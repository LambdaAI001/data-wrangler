"""FastAPI dependencies shared across routers."""

from collections.abc import AsyncIterator
from functools import partial
from typing import Annotated, cast

import structlog
from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth.permissions import Permission
from app.auth.tokens import Principal, TokenVerifier
from app.core.config import Settings
from app.core.errors import AuthenticationError, PermissionDeniedError, TooManyRequestsError
from app.core.metrics import REFUSALS
from app.db.models import User
from app.infra.rate_limit import RateLimiter
from app.infra.storage import ObjectStore
from app.infra.turn_events import TurnEvents
from app.jobs.queue import SessionJobs
from app.repositories.datasets import DatasetRepository
from app.services.artifacts import ArtifactService
from app.services.audit import AuditLog
from app.services.connections import ConnectionService
from app.services.conversations import ConversationService
from app.services.datasets import DatasetService
from app.services.glossary import GlossaryService
from app.services.health import HealthCheck, HealthChecker, check_database, check_redis
from app.services.identity import IdentityService
from app.services.workspaces import WorkspaceContext, WorkspaceService

WORKSPACE_HEADER = "X-Workspace-ID"


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory = cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)
    async with factory() as session:
        yield session


def get_health_checker(request: Request) -> HealthChecker:
    state = request.app.state
    checks: dict[str, HealthCheck] = {
        "database": partial(check_database, state.engine),
        "redis": partial(check_redis, state.redis),
        "storage": state.storage.ping,
    }
    if getattr(state, "jwks", None) is not None:
        checks["auth"] = state.jwks.ping
    return HealthChecker(checks, timeout_s=state.settings.health_check_timeout_s)


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
HealthCheckerDep = Annotated[HealthChecker, Depends(get_health_checker)]

# auto_error=False: a missing token must produce our error envelope, not FastAPI's 403.
_bearer = HTTPBearer(auto_error=False, description="Access token from Keycloak")


async def get_principal(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("An access token is required.")
    verifier = cast(TokenVerifier, request.app.state.token_verifier)
    return await verifier.verify(credentials.credentials)


async def get_current_user(
    principal: Annotated[Principal, Depends(get_principal)], session: DbSession
) -> User:
    user = await IdentityService(session).resolve(principal)
    structlog.contextvars.bind_contextvars(user_id=str(user.id))
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def require_platform_admin(
    principal: Annotated[Principal, Depends(get_principal)],
    user: CurrentUser,
    settings: SettingsDep,
) -> User:
    """The caller holds the platform admin realm role in Keycloak."""
    if settings.auth_platform_admin_role not in principal.roles:
        raise PermissionDeniedError("This requires the platform administrator role.")
    return user


PlatformAdmin = Annotated[User, Depends(require_platform_admin)]


class RateLimit:
    """Dependency enforcing per-user limits; each is ``(settings field, window seconds)``."""

    def __init__(self, bucket: str, *limits: tuple[str, int]) -> None:
        self.bucket = bucket
        self.limits = limits

    async def __call__(self, request: Request, user: CurrentUser) -> None:
        limiter = cast(RateLimiter | None, getattr(request.app.state, "rate_limiter", None))
        if limiter is None:
            return
        settings = cast(Settings, request.app.state.settings)
        for field, window_s in self.limits:
            limit = int(getattr(settings, field))
            if limit <= 0:
                continue
            decision = await limiter.hit(
                f"{self.bucket}:{window_s}", str(user.id), limit=limit, window_s=window_s
            )
            if not decision.allowed:
                structlog.get_logger(__name__).info(
                    "rate_limited", bucket=self.bucket, window_s=window_s
                )
                REFUSALS.add(1, {"reason": f"rate_limit_{self.bucket}"})
                raise TooManyRequestsError(
                    "Too many requests. Please slow down.", retry_after_s=decision.retry_after_s
                )


limit_requests = RateLimit("requests", ("rate_limit_requests_per_minute", 60))
# Questions spend LLM tokens and sandbox time; uploads spend storage and CPU.
limit_messages = RateLimit(
    "messages",
    ("rate_limit_messages_per_minute", 60),
    ("rate_limit_messages_per_day", 86_400),
)
limit_uploads = RateLimit("uploads", ("rate_limit_uploads_per_hour", 3_600))


def get_workspace_service(session: DbSession) -> WorkspaceService:
    return WorkspaceService(session)


WorkspaceServiceDep = Annotated[WorkspaceService, Depends(get_workspace_service)]


async def get_current_workspace(
    user: CurrentUser,
    service: WorkspaceServiceDep,
    workspace_id: Annotated[
        str | None,
        Header(
            alias=WORKSPACE_HEADER,
            description="Workspace to act in. Optional if you belong to exactly one.",
        ),
    ] = None,
) -> WorkspaceContext:
    context = await service.context(user, workspace_id)
    structlog.contextvars.bind_contextvars(workspace_id=str(context.id))
    return context


CurrentWorkspace = Annotated[WorkspaceContext, Depends(get_current_workspace)]


class Require:
    """Dependency that resolves the workspace and checks one permission."""

    def __init__(self, permission: Permission) -> None:
        self.permission = permission

    def __call__(self, context: CurrentWorkspace) -> WorkspaceContext:
        context.require(self.permission)
        return context


DatasetReader = Annotated[WorkspaceContext, Depends(Require(Permission.DATASETS_READ))]
DatasetWriter = Annotated[WorkspaceContext, Depends(Require(Permission.DATASETS_WRITE))]
ConversationUser = Annotated[WorkspaceContext, Depends(Require(Permission.CONVERSATIONS_USE))]


def get_storage(request: Request) -> ObjectStore:
    return cast(ObjectStore, request.app.state.storage)


StorageDep = Annotated[ObjectStore, Depends(get_storage)]


def get_dataset_service(
    session: DbSession, storage: StorageDep, settings: SettingsDep
) -> DatasetService:
    return DatasetService(
        DatasetRepository(session),
        storage,
        session,
        settings,
        AuditLog(session),
        SessionJobs(session),
    )


DatasetServiceDep = Annotated[DatasetService, Depends(get_dataset_service)]


def get_conversation_service(session: DbSession, settings: SettingsDep) -> ConversationService:
    return ConversationService(session, settings)


def get_artifact_service(request: Request) -> ArtifactService:
    return cast(ArtifactService, request.app.state.artifact_service)


ConversationServiceDep = Annotated[ConversationService, Depends(get_conversation_service)]
ArtifactServiceDep = Annotated[ArtifactService, Depends(get_artifact_service)]


def get_turn_events(request: Request) -> TurnEvents:
    return cast(TurnEvents, request.app.state.turn_events)


TurnEventsDep = Annotated[TurnEvents, Depends(get_turn_events)]


def get_connection_service(session: DbSession, settings: SettingsDep) -> ConnectionService:
    return ConnectionService(session, settings)


ConnectionServiceDep = Annotated[ConnectionService, Depends(get_connection_service)]


def get_glossary_service(session: DbSession, settings: SettingsDep) -> GlossaryService:
    return GlossaryService(session, settings)


GlossaryServiceDep = Annotated[GlossaryService, Depends(get_glossary_service)]

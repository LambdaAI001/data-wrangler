"""Application factory. Run with: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import anyio
import httpx
import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.agent.llm import build_chat_generator
from app.agent.service import AgentService
from app.api.health import router as health_router
from app.api.v1.router import api_router
from app.auth.jwks import JwksClient
from app.auth.tokens import TokenVerifier
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Environment, Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.db.session import create_engine, create_session_factory
from app.executor import CodeExecutor
from app.executor.sandbox import SandboxExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.infra.cache import create_redis
from app.infra.rate_limit import RateLimiter
from app.infra.storage import ObjectStorage, create_object_storage
from app.services.artifacts import ArtifactService
from app.services.background import BackgroundTasks
from app.services.turns import TurnRunner

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings

    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)

        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)
        app.state.rate_limiter = RateLimiter(redis)

        storage = await stack.enter_async_context(create_object_storage(settings))
        if settings.environment is Environment.LOCAL:
            await _bootstrap_local_storage(storage)

        session_factory = create_session_factory(engine)

        http = await stack.enter_async_context(
            httpx.AsyncClient(timeout=settings.health_check_timeout_s * 2)
        )
        jwks = JwksClient(http, settings.jwks_url, settings.auth_jwks_cache_s)
        app.state.jwks = jwks
        app.state.token_verifier = TokenVerifier(jwks, settings)
        generator = build_chat_generator(settings)
        if generator is None:
            logger.warning("llm_not_configured", hint="set BELLA_NVIDIA_API_KEY")
        else:
            stack.push_async_callback(generator.close_async)  # type: ignore[attr-defined]
        executor: CodeExecutor
        if settings.executor_backend == "sandbox" and settings.sandbox_token is not None:
            sandbox = SandboxExecutor(
                http,
                settings.sandbox_url,
                settings.sandbox_token.get_secret_value(),
                max_artifacts=settings.executor_max_artifacts,
                max_artifact_bytes=settings.executor_max_artifact_bytes,
            )
            app.state.sandbox = sandbox
            executor = sandbox
        else:
            logger.warning("code_runs_without_sandbox", hint="development only")
            executor = SubprocessExecutor(ExecutorLimits.from_settings(settings))
        artifact_service = ArtifactService(session_factory, storage)

        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.redis = redis
        app.state.storage = storage
        app.state.artifact_service = artifact_service
        app.state.turn_runner = TurnRunner(
            session_factory,
            AgentService(settings, generator, executor, storage),
            artifact_service,
            settings,
        )

        # Entered last, so on shutdown agent runs finish (or are cancelled) before the
        # database and storage clients above are closed.
        task_group = await stack.enter_async_context(anyio.create_task_group())
        background = BackgroundTasks(task_group)
        app.state.background = background

        logger.info("application_started", version=__version__, environment=settings.environment)
        yield
        logger.info("application_stopping", running_turns=background.active)
        await background.shutdown(settings.shutdown_grace_s)


async def _bootstrap_local_storage(storage: ObjectStorage) -> None:
    """Create the local bucket; a failure here is reported by the readiness probe instead."""
    try:
        await storage.ensure_bucket()
    except Exception as exc:  # noqa: BLE001  (any failure is reported, never fatal)
        logger.warning("storage_bootstrap_failed", bucket=storage.bucket, error=repr(exc))


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        lifespan=lifespan,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.state.settings = settings

    # Innermost: inside CORS, so even a 413 carries CORS headers for browsers.
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=settings.max_request_body_bytes,
        upload_path=f"{settings.api_v1_prefix}/datasets",
        # Multipart framing and the optional name field add a little to the file itself.
        upload_limit=settings.max_upload_bytes + 64 * 1024,
    )
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=[REQUEST_ID_HEADER],
        )
    # Added last so it wraps everything above and tags every response.
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app

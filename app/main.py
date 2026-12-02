"""Application factory. Run with: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from app import __version__
from app.api.health import router as health_router
from app.api.v1.router import api_router
from app.auth.jwks import JwksClient
from app.auth.tokens import TokenVerifier
from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import Environment, Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.core.telemetry import setup_telemetry
from app.db.session import create_engine, create_session_factory
from app.infra.cache import create_redis
from app.infra.rate_limit import RateLimiter
from app.infra.storage import ObjectStorage, create_object_storage
from app.infra.turn_events import TurnEvents
from app.services.artifacts import ArtifactService

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Clients the API needs. Agent turns and dataset processing run in workers
    (app.worker), so the API holds no LLM client, code executor or long-running tasks."""
    settings: Settings = app.state.settings

    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)
        stack.callback(setup_telemetry(settings, "bella-api", engine).shutdown)

        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)

        storage = await stack.enter_async_context(create_object_storage(settings))
        if settings.environment is Environment.LOCAL:
            await _bootstrap_local_storage(storage)

        http = await stack.enter_async_context(
            httpx.AsyncClient(timeout=settings.health_check_timeout_s * 2)
        )
        jwks = JwksClient(http, settings.jwks_url, settings.auth_jwks_cache_s)
        session_factory = create_session_factory(engine)

        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.redis = redis
        app.state.storage = storage
        app.state.jwks = jwks
        app.state.token_verifier = TokenVerifier(jwks, settings)
        app.state.rate_limiter = RateLimiter(redis)
        app.state.turn_events = TurnEvents(redis, retention_s=settings.turn_events_retention_s)
        app.state.artifact_service = ArtifactService(session_factory, storage)

        logger.info("application_started", version=__version__, environment=settings.environment)
        yield
        logger.info("application_stopping")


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
            # Content-Disposition: lets the web app name downloaded exports.
            expose_headers=[REQUEST_ID_HEADER, "Content-Disposition"],
        )
    # Added last so it wraps everything above and tags every response.
    app.add_middleware(RequestContextMiddleware)

    if settings.otel_enabled:
        # Health probes would drown out real traffic in traces.
        FastAPIInstrumentor.instrument_app(app, excluded_urls="/health/.*")
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router, prefix=settings.api_v1_prefix)
    return app

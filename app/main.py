"""Application factory. Run with: uvicorn app.main:create_app --factory"""

from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import structlog
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.health import router as health_router
from app.api.v1.router import api_router
from app.core.config import Environment, Settings, get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.db.session import create_engine, create_session_factory
from app.infra.cache import create_redis
from app.infra.storage import ObjectStorage, create_object_storage

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings

    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)

        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)

        storage = await stack.enter_async_context(create_object_storage(settings))
        if settings.environment is Environment.LOCAL:
            await _bootstrap_local_storage(storage)

        app.state.engine = engine
        app.state.session_factory = create_session_factory(engine)
        app.state.redis = redis
        app.state.storage = storage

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

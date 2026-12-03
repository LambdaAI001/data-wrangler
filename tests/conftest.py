from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.core.config import Environment, Settings
from app.main import create_app


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture
def settings() -> Settings:
    return Settings(
        _env_file=None,
        environment=Environment.TEST,
        log_json=False,
        database_url=SecretStr("postgresql+asyncpg://bella:bella@localhost:5432/bella_test"),
        redis_url=SecretStr("redis://localhost:6379/1"),
        storage_endpoint_url="http://localhost:9000",
        storage_access_key=SecretStr("test-access-key"),
        storage_secret_key=SecretStr("test-secret-key"),
        health_check_timeout_s=0.2,
        # Privacy masking has its own tests; unit tests of other parts run without it.
        privacy_enabled=False,
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # ASGITransport does not run the lifespan, so unit tests never touch real services.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client

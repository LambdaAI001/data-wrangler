"""The web app runs on its own origin: CORS must allow it, and only it."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.anyio

WEB = "http://localhost:5173"


@pytest.fixture
async def cors_client(settings: Settings) -> AsyncIterator[AsyncClient]:
    app: FastAPI = create_app(settings.model_copy(update={"cors_origins": [WEB]}))
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_preflight_allows_the_web_origin_with_auth_headers(cors_client: AsyncClient) -> None:
    response = await cors_client.options(
        "/api/v1/me",
        headers={
            "Origin": WEB,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,x-workspace-id",
        },
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == WEB
    assert "x-workspace-id" in response.headers["access-control-allow-headers"]


async def test_other_origins_are_refused(cors_client: AsyncClient) -> None:
    response = await cors_client.options(
        "/api/v1/me",
        headers={"Origin": "http://evil.example", "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 400
    assert "access-control-allow-origin" not in response.headers


async def test_download_filename_and_request_id_are_readable(cors_client: AsyncClient) -> None:
    # Exports name the file via Content-Disposition, which browsers hide unless exposed.
    response = await cors_client.get("/health/live", headers={"Origin": WEB})

    exposed = response.headers["access-control-expose-headers"].lower()
    assert "content-disposition" in exposed
    assert "x-request-id" in exposed

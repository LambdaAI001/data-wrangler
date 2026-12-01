"""Oversized bodies are refused before parsing, with the standard error envelope."""

from collections.abc import AsyncIterator

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app

pytestmark = pytest.mark.anyio


@pytest.fixture
async def small_client(settings: Settings) -> AsyncIterator[AsyncClient]:
    app: FastAPI = create_app(
        settings.model_copy(update={"max_upload_bytes": 1_000, "max_request_body_bytes": 500})
    )
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_declared_oversized_json_body_is_refused(small_client: AsyncClient) -> None:
    # Refused even before authentication: no parsing, no token check.
    response = await small_client.post("/api/v1/conversations", content=b"{" + b" " * 600 + b"}")

    assert response.status_code == 413
    body = response.json()["error"]
    assert body["code"] == "payload_too_large"
    assert body["details"] == {"max_bytes": 500}
    assert body["request_id"]


async def test_upload_route_has_its_own_larger_limit(small_client: AsyncClient) -> None:
    within_upload_limit = await small_client.post(
        "/api/v1/datasets", files={"file": ("a.csv", b"x" * 600, "text/csv")}
    )
    over = await small_client.post(
        "/api/v1/datasets", files={"file": ("a.csv", b"x" * 200_000, "text/csv")}
    )

    assert within_upload_limit.status_code == 401  # past the size check, stopped by auth
    assert over.status_code == 413


async def test_chunked_body_without_length_is_cut_off(small_client: AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        # Well-formed multipart, so the parser keeps reading until the limit stops it.
        yield (
            b"--xyz\r\n"
            b'Content-Disposition: form-data; name="file"; filename="a.csv"\r\n'
            b"Content-Type: text/csv\r\n\r\n"
        )
        for _ in range(100):
            yield b"x" * 1_000
        yield b"\r\n--xyz--\r\n"

    # A streamed body has no Content-Length, so the limit is enforced while reading.
    response = await small_client.post(
        "/api/v1/datasets",
        content=chunks(),
        headers={"Content-Type": "multipart/form-data; boundary=xyz"},
    )

    assert response.status_code == 413
    assert response.json()["error"]["code"] == "payload_too_large"

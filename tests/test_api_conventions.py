"""Cross-cutting API behaviour: request IDs and the error envelope."""

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.errors import NotFoundError
from app.core.middleware import REQUEST_ID_HEADER

pytestmark = pytest.mark.anyio


@pytest.fixture
def app_with_failing_routes(app: FastAPI) -> FastAPI:
    @app.get("/_test/not-found")
    async def raise_not_found() -> None:
        raise NotFoundError("Dataset not found.", details={"dataset_id": "abc"})

    @app.get("/_test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internal detail")

    return app


async def test_generates_request_id_when_missing(client: AsyncClient) -> None:
    response = await client.get("/health/live")

    assert len(response.headers[REQUEST_ID_HEADER]) == 32


async def test_echoes_valid_incoming_request_id(client: AsyncClient) -> None:
    response = await client.get("/health/live", headers={REQUEST_ID_HEADER: "trace-123.abc"})

    assert response.headers[REQUEST_ID_HEADER] == "trace-123.abc"


async def test_replaces_unsafe_incoming_request_id(client: AsyncClient) -> None:
    unsafe_id = "not a safe id; drop table"

    response = await client.get("/health/live", headers={REQUEST_ID_HEADER: unsafe_id})

    assert response.headers[REQUEST_ID_HEADER] != unsafe_id


async def test_unknown_route_uses_error_envelope(client: AsyncClient) -> None:
    response = await client.get("/does-not-exist")

    assert response.status_code == 404
    error = response.json()["error"]
    assert error["code"] == "not_found"
    assert error["request_id"] == response.headers[REQUEST_ID_HEADER]


@pytest.mark.usefixtures("app_with_failing_routes")
async def test_app_error_maps_to_status_and_code(client: AsyncClient) -> None:
    response = await client.get("/_test/not-found")

    assert response.status_code == 404
    assert response.json()["error"] == {
        "code": "not_found",
        "message": "Dataset not found.",
        "details": {"dataset_id": "abc"},
        "request_id": response.headers[REQUEST_ID_HEADER],
    }


@pytest.mark.usefixtures("app_with_failing_routes")
async def test_unexpected_error_hides_internal_details(client: AsyncClient) -> None:
    response = await client.get("/_test/crash")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret internal detail" not in response.text
    assert response.headers[REQUEST_ID_HEADER]

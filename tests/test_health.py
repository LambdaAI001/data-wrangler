import asyncio

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.api.deps import get_health_checker
from app.services.health import HealthCheck, HealthChecker

pytestmark = pytest.mark.anyio


async def _healthy() -> None:
    return None


async def _unreachable() -> None:
    raise ConnectionError("connection refused by db.internal:5432")


async def _slow() -> None:
    await asyncio.sleep(5)


def _use_checks(app: FastAPI, checks: dict[str, HealthCheck]) -> None:
    app.dependency_overrides[get_health_checker] = lambda: HealthChecker(checks, timeout_s=0.1)


async def test_liveness_returns_ok(client: AsyncClient) -> None:
    response = await client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readiness_is_ready_when_all_checks_pass(app: FastAPI, client: AsyncClient) -> None:
    _use_checks(app, {"database": _healthy, "redis": _healthy})

    response = await client.get("/health/ready")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ready"
    assert {c["name"] for c in body["components"]} == {"database", "redis"}


async def test_readiness_returns_503_without_leaking_error_details(
    app: FastAPI, client: AsyncClient
) -> None:
    _use_checks(app, {"database": _unreachable, "redis": _healthy})

    response = await client.get("/health/ready")

    assert response.status_code == 503
    database = next(c for c in response.json()["components"] if c["name"] == "database")
    assert database == {
        "name": "database",
        "status": "down",
        "latency_ms": database["latency_ms"],
        "error": "ConnectionError",
    }
    assert "db.internal" not in response.text


async def test_readiness_marks_slow_dependency_as_down(app: FastAPI, client: AsyncClient) -> None:
    _use_checks(app, {"storage": _slow})

    response = await client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["components"][0]["error"] == "TimeoutError"

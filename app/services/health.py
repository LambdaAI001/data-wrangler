"""Dependency health checks used by the readiness probe."""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import cast

import structlog
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.schemas.health import ComponentHealth, ComponentStatus, ReadinessResponse

logger = structlog.get_logger(__name__)

HealthCheck = Callable[[], Awaitable[None]]


async def check_database(engine: AsyncEngine) -> None:
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))


async def check_redis(redis: Redis) -> None:
    await redis.ping()


class HealthChecker:
    """Runs all checks concurrently, each with its own timeout."""

    def __init__(self, checks: Mapping[str, HealthCheck], *, timeout_s: float) -> None:
        self._checks = checks
        self._timeout_s = timeout_s

    async def run(self) -> ReadinessResponse:
        components = await asyncio.gather(
            *(self._run_check(name, check) for name, check in self._checks.items())
        )
        ready = all(component.status is ComponentStatus.UP for component in components)
        return ReadinessResponse(
            status="ready" if ready else "not_ready",
            components=list(components),
        )

    async def _run_check(self, name: str, check: HealthCheck) -> ComponentHealth:
        started = time.perf_counter()
        try:
            async with asyncio.timeout(self._timeout_s):
                await check()
        except Exception as exc:  # noqa: BLE001  (a failing check must never crash the probe)
            logger.warning("health_check_failed", component=name, error=repr(exc))
            # Expose only the error type; details may contain hostnames or credentials.
            return ComponentHealth(
                name=name,
                status=ComponentStatus.DOWN,
                latency_ms=_elapsed_ms(started),
                error=type(exc).__name__,
            )
        return ComponentHealth(
            name=name, status=ComponentStatus.UP, latency_ms=_elapsed_ms(started)
        )


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)

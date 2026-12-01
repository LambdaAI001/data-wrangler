"""Turn event streams against real Redis."""

import time
import uuid
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis

from app.core.config import Settings
from app.infra.turn_events import Event, TurnEvents

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
async def events(integration_settings: Settings) -> AsyncIterator[TurnEvents]:
    redis = Redis.from_url(integration_settings.redis_url.get_secret_value(), decode_responses=True)
    yield TurnEvents(redis, prefix=f"test:{uuid.uuid4()}", retention_s=60)
    await redis.aclose()


async def test_reader_gets_events_published_before_it_started(events: TurnEvents) -> None:
    await events.publish("t1", "tool_call", {"tool": "run_python"})
    await events.publish("t1", "done", {})

    received = [item async for item in events.read("t1", block_s=1) if item is not None]

    assert received == [("tool_call", {"tool": "run_python"}), ("done", {})]
    assert await events.exists("t1")
    assert not await events.exists("never-published")


async def test_idle_wait_longer_than_the_socket_timeout_does_not_fail(
    events: TurnEvents,
) -> None:
    # Regression: one long blocking read outlived redis-py's 5 s socket timeout and raised
    # TimeoutError, breaking every turn whose first event took longer than that.
    started = time.monotonic()
    first: Event | None = ("unset", {})
    async for item in events.read("quiet-turn", block_s=6):
        first = item
        break

    assert first is None  # a heartbeat tick, not an error
    assert time.monotonic() - started >= 6

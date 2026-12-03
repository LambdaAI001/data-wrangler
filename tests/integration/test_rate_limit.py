"""Rate limits against real Redis."""

import uuid
from collections.abc import AsyncIterator
from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from redis.asyncio import Redis

from app.core.config import Settings
from app.infra.rate_limit import RateLimiter
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
async def limiter(integration_settings: Settings) -> AsyncIterator[RateLimiter]:
    redis = Redis.from_url(integration_settings.redis_url.get_secret_value())
    # A unique prefix keeps runs independent without flushing the database.
    yield RateLimiter(redis, prefix=f"test:{uuid.uuid4()}")
    await redis.aclose()


async def test_allows_up_to_the_limit_then_reports_retry_after(limiter: RateLimiter) -> None:
    decisions = [await limiter.hit("b", "u1", limit=3, window_s=60) for _ in range(4)]

    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert 1 <= decisions[-1].retry_after_s <= 60
    # Other users and buckets are counted separately.
    assert (await limiter.hit("b", "u2", limit=3, window_s=60)).allowed
    assert (await limiter.hit("other", "u1", limit=3, window_s=60)).allowed


async def test_message_limit_returns_429_with_retry_after(
    live: LiveApp, limiter: RateLimiter
) -> None:
    live.settings = live.settings.model_copy(update={"rate_limit_messages_per_minute": 1})
    generator = ScriptedChatGenerator(
        [tool_call("run_python", code="1"), answer("first"), tool_call("run_python", code="2")]
    )
    async with live.client(
        cast(ChatGenerator, generator), FakeExecutor(), rate_limiter=limiter
    ) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
        url = f"/api/v1/conversations/{conversation_id}/messages"
        first = await client.post(url, json={"content": "one"})
        second = await client.post(url, json={"content": "two"})
        other_calls = await client.get("/api/v1/datasets")

    assert first.status_code == 200
    assert second.status_code == 429
    assert second.json()["error"]["code"] == "rate_limited"
    assert int(second.headers["retry-after"]) >= 1
    assert other_calls.status_code == 200  # only questions are limited this tightly


async def test_general_request_limit_applies_to_every_route(
    live: LiveApp, limiter: RateLimiter
) -> None:
    live.settings = live.settings.model_copy(update={"rate_limit_requests_per_minute": 2})
    async with live.client(None, rate_limiter=limiter) as client:
        statuses = [(await client.get("/api/v1/me")).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]

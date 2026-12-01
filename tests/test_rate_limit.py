"""The rate limiter must fail open when Redis is unreachable."""

import pytest
from redis.asyncio import Redis

from app.infra.rate_limit import RateLimiter

pytestmark = pytest.mark.anyio


async def test_unreachable_redis_allows_requests() -> None:
    # Port 1 refuses connections immediately.
    redis = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.2)
    try:
        decision = await RateLimiter(redis).hit("test", "user", limit=1, window_s=60)
    finally:
        await redis.aclose()
    assert decision.allowed

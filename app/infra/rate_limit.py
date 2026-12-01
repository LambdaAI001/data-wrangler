"""Per-user request limits, counted in Redis."""

import time
from dataclasses import dataclass

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    retry_after_s: int


class RateLimiter:
    """Fixed-window counters: at most ``limit`` hits per ``window_s`` per key.

    Fixed windows can allow up to twice the limit across a window boundary; that is an
    acceptable trade for one Redis round trip per check. If Redis is unreachable the
    request is allowed (and logged): an outage of the limiter must not take the API down.
    """

    def __init__(self, redis: Redis, prefix: str = "bella:rl") -> None:
        self._redis = redis
        self._prefix = prefix

    async def hit(self, bucket: str, subject: str, *, limit: int, window_s: int) -> Decision:
        now = time.time()
        window = int(now // window_s)
        key = f"{self._prefix}:{bucket}:{subject}:{window}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_s + 1, nx=True)
                count, _ = await pipe.execute()
        except RedisError:
            logger.warning("rate_limiter_unavailable", bucket=bucket, exc_info=True)
            return Decision(allowed=True, retry_after_s=0)
        if int(count) <= limit:
            return Decision(allowed=True, retry_after_s=0)
        retry_after = max(int((window + 1) * window_s - now), 1)
        return Decision(allowed=False, retry_after_s=retry_after)

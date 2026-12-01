"""Signing keys of the identity provider, fetched from its JWKS endpoint and cached."""

import time
from typing import Any, Protocol

import anyio
import httpx
import structlog
from jwt import PyJWK, PyJWKSet
from jwt.exceptions import PyJWKSetError

logger = structlog.get_logger(__name__)

# After a miss, do not refetch more often than this: an attacker sending random key ids
# must not turn every request into a call to Keycloak.
_MIN_REFRESH_INTERVAL_S = 30.0


class KeySource(Protocol):
    async def get_key(self, key_id: str) -> PyJWK | None: ...


class JwksClient:
    """Caches the key set; refetches when it expires or an unknown key id appears.

    Refetching on an unknown ``kid`` is what makes Keycloak key rotation work without a
    restart.
    """

    def __init__(self, http: httpx.AsyncClient, url: str, cache_s: float) -> None:
        self._http = http
        self._url = url
        self._cache_s = cache_s
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = float("-inf")
        self._lock = anyio.Lock()

    async def get_key(self, key_id: str) -> PyJWK | None:
        now = time.monotonic()
        if key_id not in self._keys or now - self._fetched_at > self._cache_s:
            async with self._lock:
                stale = time.monotonic() - self._fetched_at
                if (key_id not in self._keys and stale > _MIN_REFRESH_INTERVAL_S) or (
                    stale > self._cache_s
                ):
                    await self._refresh()
        return self._keys.get(key_id)

    async def ping(self) -> None:
        """Raise if the key set cannot be fetched (used by the readiness probe)."""
        response = await self._http.get(self._url)
        response.raise_for_status()

    async def _refresh(self) -> None:
        response = await self._http.get(self._url)
        response.raise_for_status()
        self._keys = _parse(response.json())
        self._fetched_at = time.monotonic()
        logger.info("jwks_refreshed", keys=len(self._keys))


def _parse(document: dict[str, Any]) -> dict[str, PyJWK]:
    try:
        key_set = PyJWKSet.from_dict(document)
    except PyJWKSetError:
        return {}
    # Only signing keys are usable; Keycloak also publishes encryption keys.
    return {
        key.key_id: key
        for key in key_set.keys
        if key.key_id and key.public_key_use in (None, "sig")
    }

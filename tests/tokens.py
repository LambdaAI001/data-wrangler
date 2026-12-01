"""Signed test tokens: a local RSA key stands in for Keycloak's."""

import json
import time
import uuid
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt import PyJWK

from app.core.config import Settings

KEY_ID = "test-key"
_PRIVATE_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_PUBLIC_JWK = PyJWK(
    {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(_PRIVATE_KEY.public_key())), "kid": KEY_ID}
)


class StaticKeys:
    """A KeySource holding the test key only."""

    def __init__(self) -> None:
        self.lookups: list[str] = []

    async def get_key(self, key_id: str) -> PyJWK | None:
        self.lookups.append(key_id)
        return _PUBLIC_JWK if key_id == KEY_ID else None

    async def ping(self) -> None:
        return None


def make_token(
    settings: Settings,
    *,
    subject: str | None = None,
    email: str | None = "alice@example.com",
    name: str | None = "Alice",
    key: Any = None,
    kid: str = KEY_ID,
    algorithm: str = "RS256",
    **overrides: Any,
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": settings.auth_issuer,
        "aud": settings.auth_audience,
        "sub": subject or str(uuid.uuid4()),
        "iat": now,
        "exp": now + 300,
        "email": email,
        "name": name,
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}
    return jwt.encode(claims, key or _PRIVATE_KEY, algorithm=algorithm, headers={"kid": kid})

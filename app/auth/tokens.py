"""Bearer token verification."""

from dataclasses import dataclass

import jwt
import structlog

from app.auth.jwks import KeySource
from app.core.config import Settings
from app.core.errors import AuthenticationError

logger = structlog.get_logger(__name__)

# Asymmetric only: accepting HS256 would let anyone holding a public key forge tokens.
_ALGORITHMS = ["RS256", "RS384", "RS512", "ES256", "ES384", "PS256"]
_INVALID = "The access token is missing, invalid or expired."


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller, as asserted by the identity provider."""

    issuer: str
    subject: str
    email: str | None
    name: str | None
    roles: frozenset[str] = frozenset()
    """Keycloak realm roles (``realm_access.roles``), e.g. the platform admin role."""


class TokenVerifier:
    def __init__(self, keys: KeySource, settings: Settings) -> None:
        self._keys = keys
        self._settings = settings

    async def verify(self, token: str) -> Principal:
        """Check signature, issuer, audience and expiry. Every failure is the same 401."""
        try:
            header = jwt.get_unverified_header(token)
            key_id = header.get("kid")
            if not isinstance(key_id, str) or header.get("alg") not in _ALGORITHMS:
                raise AuthenticationError(_INVALID)
            key = await self._keys.get_key(key_id)
            if key is None:
                raise AuthenticationError(_INVALID)
            claims = jwt.decode(
                token,
                key=key,
                algorithms=_ALGORITHMS,
                audience=self._settings.auth_audience,
                issuer=self._settings.auth_issuer,
                leeway=self._settings.auth_leeway_s,
                options={"require": ["exp", "iat", "sub", "iss", "aud"]},
            )
        except AuthenticationError:
            logger.info("token_rejected", reason="unknown_key_or_algorithm")
            raise
        except jwt.PyJWTError as exc:
            logger.info("token_rejected", reason=type(exc).__name__)
            raise AuthenticationError(_INVALID) from exc

        name = claims.get("name") or claims.get("preferred_username")
        return Principal(
            issuer=claims["iss"],
            subject=claims["sub"],
            email=claims.get("email") if isinstance(claims.get("email"), str) else None,
            name=name if isinstance(name, str) else None,
            roles=_realm_roles(claims),
        )


def _realm_roles(claims: dict[str, object]) -> frozenset[str]:
    access = claims.get("realm_access")
    roles = access.get("roles") if isinstance(access, dict) else None
    if not isinstance(roles, list):
        return frozenset()
    return frozenset(role for role in roles if isinstance(role, str))

"""Token verification, the role table and the membership rules (no database)."""

import time
import uuid

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import AsyncClient

from app.auth.jwks import JwksClient
from app.auth.permissions import Permission, has_permission
from app.auth.tokens import TokenVerifier
from app.core.config import Settings
from app.core.errors import AuthenticationError, PermissionDeniedError
from app.db.models import WorkspaceMembership, WorkspaceRole
from app.services.workspaces import WorkspaceContext, _check_can_grant, _check_can_manage
from tests.tokens import KEY_ID, StaticKeys, make_token

pytestmark = pytest.mark.anyio


@pytest.fixture
def verifier(settings: Settings) -> TokenVerifier:
    return TokenVerifier(StaticKeys(), settings)


async def test_valid_token_yields_principal(verifier: TokenVerifier, settings: Settings) -> None:
    principal = await verifier.verify(
        make_token(settings, subject="kc-123", email="a@example.com", name="Ann")
    )

    assert (principal.subject, principal.email, principal.name) == (
        "kc-123",
        "a@example.com",
        "Ann",
    )
    assert principal.issuer == settings.auth_issuer


@pytest.mark.parametrize(
    "overrides",
    [
        {"exp": int(time.time()) - 3600},
        {"aud": "some-other-api"},
        {"iss": "https://evil.example.com/realms/bella"},
        {"sub": None},
    ],
    ids=["expired", "wrong-audience", "wrong-issuer", "no-subject"],
)
async def test_invalid_claims_are_rejected(
    verifier: TokenVerifier, settings: Settings, overrides: dict[str, object]
) -> None:
    with pytest.raises(AuthenticationError):
        await verifier.verify(make_token(settings, **overrides))  # type: ignore[arg-type]


async def test_token_signed_by_another_key_is_rejected(
    verifier: TokenVerifier, settings: Settings
) -> None:
    attacker_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(AuthenticationError):
        await verifier.verify(make_token(settings, key=attacker_key))


async def test_unknown_key_id_is_rejected(verifier: TokenVerifier, settings: Settings) -> None:
    with pytest.raises(AuthenticationError):
        await verifier.verify(make_token(settings, kid="rotated-away"))


async def test_symmetric_algorithm_is_rejected(verifier: TokenVerifier, settings: Settings) -> None:
    # HS256 signed with a guessable secret must never be accepted.
    forged = make_token(settings, key="s" * 32, algorithm="HS256")
    with pytest.raises(AuthenticationError):
        await verifier.verify(forged)


async def test_garbage_is_rejected(verifier: TokenVerifier) -> None:
    with pytest.raises(AuthenticationError):
        await verifier.verify("not-a-jwt")


async def test_v1_routes_require_a_token(app: FastAPI, client: AsyncClient) -> None:
    for method, path in [
        ("GET", "/api/v1/me"),
        ("GET", "/api/v1/datasets"),
        ("POST", "/api/v1/conversations"),
        ("GET", f"/api/v1/artifacts/{uuid.uuid4()}"),
    ]:
        response = await client.request(method, path)
        assert response.status_code == 401, path
        assert response.json()["error"]["code"] == "unauthenticated"
        assert response.headers["www-authenticate"].startswith("Bearer")


async def test_health_stays_public(client: AsyncClient) -> None:
    assert (await client.get("/health/live")).status_code == 200


# --- JWKS cache -------------------------------------------------------------------------


async def test_jwks_is_cached_and_refetched_for_unknown_key_ids(settings: Settings) -> None:
    calls = 0
    public = StaticKeys()
    jwk = (await public.get_key(KEY_ID))._jwk_data  # type: ignore[union-attr]

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={"keys": [jwk]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        jwks = JwksClient(http, "https://idp.example.com/certs", cache_s=300)
        assert await jwks.get_key(KEY_ID) is not None
        assert await jwks.get_key(KEY_ID) is not None
        assert calls == 1  # cached
        assert await jwks.get_key("unknown") is None
        assert await jwks.get_key("unknown") is None
        assert calls == 1  # unknown ids do not hammer the identity provider


# --- roles ------------------------------------------------------------------------------


def test_role_permissions() -> None:
    viewer, member, admin, owner = (
        WorkspaceRole.VIEWER,
        WorkspaceRole.MEMBER,
        WorkspaceRole.ADMIN,
        WorkspaceRole.OWNER,
    )
    assert has_permission(viewer, Permission.CONVERSATIONS_USE)
    assert not has_permission(viewer, Permission.DATASETS_WRITE)
    assert has_permission(member, Permission.DATASETS_WRITE)
    assert not has_permission(member, Permission.CONVERSATIONS_READ_ALL)
    assert not has_permission(member, Permission.MEMBERS_MANAGE)
    for role in (admin, owner):
        assert has_permission(role, Permission.MEMBERS_MANAGE)
        assert has_permission(role, Permission.AUDIT_READ)
        assert has_permission(role, Permission.CONVERSATIONS_READ_ALL)


def _context(role: WorkspaceRole) -> WorkspaceContext:
    return WorkspaceContext(id=uuid.uuid4(), user_id=uuid.uuid4(), role=role)


@pytest.mark.parametrize(
    ("actor", "grant", "allowed"),
    [
        (WorkspaceRole.OWNER, WorkspaceRole.OWNER, True),
        (WorkspaceRole.ADMIN, WorkspaceRole.MEMBER, True),
        (WorkspaceRole.ADMIN, WorkspaceRole.ADMIN, False),
        (WorkspaceRole.ADMIN, WorkspaceRole.OWNER, False),
    ],
)
def test_who_may_grant_which_role(
    actor: WorkspaceRole, grant: WorkspaceRole, allowed: bool
) -> None:
    if allowed:
        _check_can_grant(_context(actor), grant)
    else:
        with pytest.raises(PermissionDeniedError):
            _check_can_grant(_context(actor), grant)


def test_admin_cannot_manage_an_owner_or_another_admin() -> None:
    for target in (WorkspaceRole.OWNER, WorkspaceRole.ADMIN):
        with pytest.raises(PermissionDeniedError):
            _check_can_manage(_context(WorkspaceRole.ADMIN), WorkspaceMembership(role=target))
    _check_can_manage(_context(WorkspaceRole.OWNER), WorkspaceMembership(role=WorkspaceRole.OWNER))


def test_context_require_raises_for_missing_permission() -> None:
    with pytest.raises(PermissionDeniedError):
        _context(WorkspaceRole.VIEWER).require(Permission.DATASETS_WRITE)


async def test_realm_roles_are_read_from_the_token(
    verifier: TokenVerifier, settings: Settings
) -> None:
    with_role = await verifier.verify(
        make_token(settings, realm_access={"roles": ["bella-admin", "offline_access"]})
    )
    without = await verifier.verify(make_token(settings))
    malformed = await verifier.verify(make_token(settings, realm_access={"roles": "bella-admin"}))

    assert with_role.roles == frozenset({"bella-admin", "offline_access"})
    assert without.roles == frozenset()
    assert malformed.roles == frozenset()  # a string is not a role list

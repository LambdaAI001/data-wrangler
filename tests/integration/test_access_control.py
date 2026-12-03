"""Authentication, workspaces, roles and privacy against the real database."""

import uuid
from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from httpx import AsyncClient

from app.db.models import Artifact, Conversation, User, WorkspaceRole
from tests.fakes import FakeExecutor, ScriptedChatGenerator
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CSV = b"a,b\n1,2\n"


def _newcomer(live: LiveApp, email: str = "carol@example.com") -> User:
    """A user who exists only in Keycloak so far (never signed in to Bella)."""
    return User(
        issuer=live.settings.auth_issuer,
        subject=f"kc-{uuid.uuid4()}",
        email=email,
        display_name="Carol",
    )


async def test_first_login_creates_user_with_personal_workspace(live: LiveApp) -> None:
    carol = _newcomer(live)
    async with live.client(None, as_user=carol, workspace_id=None) as client:
        first = (await client.get("/api/v1/me")).json()
        second = (await client.get("/api/v1/me")).json()
        # With exactly one workspace, the header is optional.
        datasets = await client.get("/api/v1/datasets")

    assert first["id"] == second["id"]
    assert first["email"] == "carol@example.com"
    [workspace] = first["workspaces"]
    assert workspace["name"] == "Carol's workspace"
    assert workspace["role"] == "owner"
    assert datasets.status_code == 200


async def test_workspace_header_is_needed_with_several_workspaces(live: LiveApp) -> None:
    carol = _newcomer(live)
    async with live.client(None, as_user=carol, workspace_id=None) as client:
        await client.get("/api/v1/me")  # first login: personal workspace
    async with live.client(None) as owner:
        added = await owner.post(
            f"/api/v1/workspaces/{live.workspace_id}/members",
            json={"email": "carol@example.com", "role": "member"},
        )
        assert added.status_code == 201, added.text

    async with live.client(None, as_user=carol, workspace_id=None) as client:
        ambiguous = await client.get("/api/v1/datasets")
    async with live.client(None, as_user=carol) as client:
        chosen = await client.get("/api/v1/datasets")

    assert ambiguous.status_code == 400
    assert "X-Workspace-ID" in ambiguous.json()["error"]["message"]
    assert chosen.status_code == 200


@pytest.mark.parametrize("workspace_id", [str(uuid.uuid4()), "not-a-uuid"])
async def test_foreign_or_bogus_workspace_is_not_found(live: LiveApp, workspace_id: str) -> None:
    async with live.client(None) as client:
        response = await client.get("/api/v1/datasets", headers={"X-Workspace-ID": workspace_id})
    assert response.status_code == 404


async def test_outsider_cannot_reach_workspace_data(live: LiveApp) -> None:
    async with live.client(None) as owner:
        upload = await owner.post("/api/v1/datasets", files={"file": ("a.csv", CSV, "text/csv")})
        dataset_id = upload.json()["datasets"][0]["id"]
    outsider = await live.add_user(role=None, email="mallory@example.com")

    async with live.client(None, as_user=outsider) as client:
        listing = await client.get("/api/v1/datasets")
        direct = await client.get(f"/api/v1/datasets/{dataset_id}")

    assert listing.status_code == 404  # not a member of the live workspace
    assert direct.status_code == 404


async def test_viewer_can_read_and_ask_but_not_change_datasets(live: LiveApp) -> None:
    viewer = await live.add_user(WorkspaceRole.VIEWER, "vera@example.com")
    async with live.client(None, FakeExecutor(), as_user=viewer) as client:
        listing = await client.get("/api/v1/datasets")
        upload = await client.post("/api/v1/datasets", files={"file": ("a.csv", CSV, "text/csv")})
        conversation = await client.post("/api/v1/conversations", json={})

    assert listing.status_code == 200
    assert upload.status_code == 403
    assert upload.json()["error"]["code"] == "permission_denied"
    assert conversation.status_code == 201


async def test_conversations_are_private_to_their_creator(live: LiveApp) -> None:
    bob = await live.add_user(WorkspaceRole.MEMBER, "bob@example.com")
    carol = await live.add_user(WorkspaceRole.MEMBER, "carol@example.com")
    async with live.client(None, as_user=bob) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
    async with live.session_factory() as session:
        artifact = Artifact(
            workspace_id=live.workspace_id,
            conversation_id=uuid.UUID(conversation_id),
            filename="chart_1.png",
            content_type="image/png",
            size_bytes=4,
            storage_key="unused",
        )
        session.add(artifact)
        await session.commit()

    async with live.client(None, as_user=carol) as client:
        peer_read = await client.get(f"/api/v1/conversations/{conversation_id}")
        peer_artifact = await client.get(f"/api/v1/artifacts/{artifact.id}")
    async with live.client(None) as owner:
        admin_read = await owner.get(f"/api/v1/conversations/{conversation_id}")

    assert peer_read.status_code == 404
    assert peer_artifact.status_code == 404
    assert admin_read.status_code == 200  # owners and admins can oversee


async def test_admin_cannot_post_into_another_users_conversation(live: LiveApp) -> None:
    bob = await live.add_user(WorkspaceRole.MEMBER, "bob@example.com")
    async with live.client(None, as_user=bob) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
    async with live.session_factory() as session:
        conversation = await session.get(Conversation, uuid.UUID(conversation_id))
        assert conversation is not None
        assert conversation.created_by == bob.id

    generator = cast(ChatGenerator, ScriptedChatGenerator([]))
    async with live.client(generator, FakeExecutor()) as owner:
        response = await owner.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "hi"}
        )

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


async def _members(client: AsyncClient, workspace_id: uuid.UUID) -> dict[str, str]:
    response = await client.get(f"/api/v1/workspaces/{workspace_id}/members")
    assert response.status_code == 200, response.text
    return {m["email"]: m["role"] for m in response.json()}


async def test_membership_management_rules(live: LiveApp) -> None:
    bob = await live.add_user(role=None, email="bob@example.com")
    admin = await live.add_user(WorkspaceRole.ADMIN, "ada@example.com")
    members_url = f"/api/v1/workspaces/{live.workspace_id}/members"

    async with live.client(None) as owner:
        unknown = await owner.post(members_url, json={"email": "ghost@example.com"})
        added = await owner.post(members_url, json={"email": "BOB@example.com", "role": "viewer"})
        duplicate = await owner.post(members_url, json={"email": "bob@example.com"})
        last_owner = await owner.patch(f"{members_url}/{live.owner.id}", json={"role": "member"})
        assert await _members(owner, live.workspace_id) == {
            "alice@example.com": "owner",
            "ada@example.com": "admin",
            "bob@example.com": "viewer",
        }

    async with live.client(None, as_user=admin) as client:
        promote_to_admin = await client.patch(f"{members_url}/{bob.id}", json={"role": "admin"})
        promote_to_member = await client.patch(f"{members_url}/{bob.id}", json={"role": "member"})
        touch_owner = await client.delete(f"{members_url}/{live.owner.id}")
        remove_bob = await client.delete(f"{members_url}/{bob.id}")

    async with live.client(None, as_user=bob) as client:
        after_removal = await client.get("/api/v1/datasets")

    assert unknown.status_code == 404
    assert added.status_code == 201
    assert duplicate.status_code == 409
    assert last_owner.status_code == 409
    assert promote_to_admin.status_code == 403
    assert promote_to_member.status_code == 200
    assert touch_owner.status_code == 403
    assert remove_bob.status_code == 204
    assert after_removal.status_code in (400, 404)  # no longer a member


async def test_viewer_can_list_but_not_manage_members(live: LiveApp) -> None:
    viewer = await live.add_user(WorkspaceRole.VIEWER, "vera@example.com")
    async with live.client(None, as_user=viewer) as client:
        listing = await client.get(f"/api/v1/workspaces/{live.workspace_id}/members")
        adding = await client.post(
            f"/api/v1/workspaces/{live.workspace_id}/members", json={"email": "x@example.com"}
        )
    assert listing.status_code == 200
    assert adding.status_code == 403


async def test_create_workspace_makes_caller_owner(live: LiveApp) -> None:
    async with live.client(None) as client:
        created = await client.post("/api/v1/workspaces", json={"name": "Finance"})
        mine = (await client.get("/api/v1/workspaces")).json()

    assert created.status_code == 201
    assert created.json()["role"] == "owner"
    assert {w["name"] for w in mine} == {"Live workspace", "Finance"}

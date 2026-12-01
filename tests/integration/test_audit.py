"""The audit trail, recorded by real requests and read through the API."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from app.db.models import User, WorkspaceRole
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.conftest import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_actions_are_audited_and_readable_by_admins(live: LiveApp) -> None:
    await live.add_user(role=None, email="bob@example.com")
    audit_url = f"/api/v1/workspaces/{live.workspace_id}/audit-events"

    async with live.client(None) as owner:
        upload = await owner.post(
            "/api/v1/datasets",
            files={"file": ("sales.csv", b"a,b\n1,2\n", "text/csv")},
            headers={"User-Agent": "audit-test/1.0"},
        )
        dataset_id = upload.json()["datasets"][0]["id"]
        await owner.delete(f"/api/v1/datasets/{dataset_id}")
        await owner.post("/api/v1/conversations", json={})
        await owner.post(
            f"/api/v1/workspaces/{live.workspace_id}/members",
            json={"email": "bob@example.com", "role": "viewer"},
        )
        events = (await owner.get(audit_url)).json()

    actions = [e["action"] for e in events]
    assert actions == [  # newest first
        "member.added",
        "conversation.created",
        "dataset.deleted",
        "dataset.uploaded",
    ]
    uploaded = events[-1]
    assert uploaded["actor_id"] == str(live.owner.id)
    assert uploaded["details"]["filename"] == "sales.csv"
    assert uploaded["details"]["dataset_ids"] == [dataset_id]
    assert uploaded["user_agent"] == "audit-test/1.0"
    assert uploaded["request_id"]
    assert events[0]["details"] == {"role": "viewer"}


async def test_audit_log_pages_with_before(live: LiveApp) -> None:
    async with live.client(None) as owner:
        for _ in range(3):
            await owner.post("/api/v1/conversations", json={})
        url = f"/api/v1/workspaces/{live.workspace_id}/audit-events"
        first_page = (await owner.get(url, params={"limit": 2})).json()
        rest = (
            await owner.get(url, params={"limit": 2, "before": first_page[-1]["created_at"]})
        ).json()

    assert len(first_page) == 2
    assert len(rest) == 1
    assert {e["id"] for e in first_page}.isdisjoint({e["id"] for e in rest})


async def test_members_cannot_read_the_audit_log(live: LiveApp) -> None:
    member = await live.add_user(WorkspaceRole.MEMBER, "mia@example.com")
    async with live.client(None, as_user=member) as client:
        response = await client.get(f"/api/v1/workspaces/{live.workspace_id}/audit-events")
    assert response.status_code == 403


async def test_message_content_is_not_audited(live: LiveApp) -> None:
    secret_question = "Is our merger with ACME going ahead?"
    generator = ScriptedChatGenerator([tool_call("run_python", code="1"), answer("ok")])
    async with live.client(cast(ChatGenerator, generator), FakeExecutor()) as owner:
        conversation_id = (await owner.post("/api/v1/conversations", json={})).json()["id"]
        await owner.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": secret_question},
        )
        events = (await owner.get(f"/api/v1/workspaces/{live.workspace_id}/audit-events")).json()

    message_event = next(e for e in events if e["action"] == "message.created")
    assert message_event["details"] == {"chars": len(secret_question)}
    assert "ACME" not in str(events)


async def test_first_login_is_audited(live: LiveApp) -> None:
    newcomer = User(
        issuer=live.settings.auth_issuer,
        subject="kc-new-user",
        email="nina@example.com",
        display_name="Nina",
    )
    async with live.client(None, as_user=newcomer, workspace_id=None) as client:
        me = (await client.get("/api/v1/me")).json()
        personal = me["workspaces"][0]["id"]
        events = (await client.get(f"/api/v1/workspaces/{personal}/audit-events")).json()

    assert [e["action"] for e in events] == ["user.provisioned"]
    assert events[0]["actor_id"] == me["id"]

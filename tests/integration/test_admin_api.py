"""Platform admin API and conversation list/delete, against the real database."""

import uuid
from datetime import timedelta
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from sqlalchemy import update

from app.db.models import Artifact, Message, MessageRole, WorkspaceRole
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import CHART_CODE
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

ADMIN = ("bella-admin",)


def _turns(count: int, code: str = "print(1)") -> ChatGenerator:
    script: list[Any] = []
    for n in range(count):
        script += [tool_call("run_python", code=code), answer(f"Answer {n}.")]
    return cast(ChatGenerator, ScriptedChatGenerator(script))


async def test_admin_api_requires_the_platform_role(live: LiveApp) -> None:
    async with live.client(None) as owner:  # a workspace owner is not a platform admin
        response = await owner.get("/api/v1/admin/workspaces")
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "permission_denied"


async def test_admin_sees_workspaces_users_and_usage(live: LiveApp) -> None:
    await live.add_user(WorkspaceRole.MEMBER, "mia@example.com")
    async with live.client(_turns(1), FakeExecutor()) as owner:
        conversation_id = (await owner.post("/api/v1/conversations", json={})).json()["id"]
        await owner.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Q?"}
        )
    async with live.client(None, roles=ADMIN) as admin:
        workspaces = (await admin.get("/api/v1/admin/workspaces")).json()
        searched = (await admin.get("/api/v1/admin/users", params={"search": "MIA@"})).json()
        usage = (await admin.get("/api/v1/admin/usage", params={"group_by": "workspace"})).json()
        budget = await admin.put(
            f"/api/v1/admin/workspaces/{live.workspace_id}/budget",
            json={"monthly_token_budget": 5000},
        )
        audit = (await admin.get(f"/api/v1/workspaces/{live.workspace_id}/audit-events")).json()

    live_workspace = next(w for w in workspaces["items"] if w["id"] == str(live.workspace_id))
    assert live_workspace["members"] == 2
    assert live_workspace["tokens_this_month"] == 42
    assert live_workspace["owner_email"] == live.owner.email
    assert [u["email"] for u in searched["items"]] == ["mia@example.com"]
    assert [(row["key"], row["answers"]) for row in usage] == [(str(live.workspace_id), 1)]
    assert budget.status_code == 200
    assert budget.json()["monthly_token_budget"] == 5000
    assert audit[0]["details"]["by"] == "platform_admin"


async def test_conversation_list_shows_only_mine_newest_first(live: LiveApp) -> None:
    bob = await live.add_user(WorkspaceRole.MEMBER, "bob@example.com")
    async with live.client(_turns(1), FakeExecutor()) as owner:
        older = (await owner.post("/api/v1/conversations", json={"title": "Older"})).json()["id"]
        newer = (await owner.post("/api/v1/conversations", json={"title": "Newer"})).json()["id"]
        await owner.post(f"/api/v1/conversations/{older}/messages", json={"content": "Q?"})
        mine = (await owner.get("/api/v1/conversations")).json()
    async with live.client(None, as_user=bob) as client:
        bobs = (await client.get("/api/v1/conversations")).json()

    assert [c["id"] for c in mine["items"]] == [older, newer]  # activity moved 'Older' up
    assert mine["items"][0]["message_count"] == 2
    assert mine["total"] == 2
    assert bobs["total"] == 0


async def test_delete_removes_messages_and_charts(live: LiveApp) -> None:
    carol = await live.add_user(WorkspaceRole.ADMIN, "carol@example.com")
    async with live.client(_turns(1, code=CHART_CODE)) as owner:
        upload = await owner.post(
            "/api/v1/datasets",
            files={
                "file": ("balance.csv", b"Year,Household net worth\n2007,1\n2025,2\n", "text/csv")
            },
        )
        await live.run_jobs()
        dataset_id = upload.json()["datasets"][0]["id"]
        conversation_id = (
            await owner.post("/api/v1/conversations", json={"dataset_ids": [dataset_id]})
        ).json()["id"]
        await owner.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Q?"}
        )
        async with live.session_factory() as session:
            keys = [
                a.storage_key for a in (await session.execute(Artifact.__table__.select())).all()
            ]
        assert keys  # the chart code (which uses df_balance) produced at least one chart
        assert all([await live.storage.exists(k) for k in keys])

        async with live.client(None, as_user=carol) as admin:  # admins read, never delete
            by_admin = await admin.delete(f"/api/v1/conversations/{conversation_id}")
        deleted = await owner.delete(f"/api/v1/conversations/{conversation_id}")
        gone = await owner.get(f"/api/v1/conversations/{conversation_id}")

    assert by_admin.status_code == 403
    assert deleted.status_code == 204
    assert gone.status_code == 404
    assert not any([await live.storage.exists(k) for k in keys])


async def test_conversation_cannot_be_deleted_mid_answer(live: LiveApp) -> None:
    async with live.client(None) as owner:
        conversation_id = (await owner.post("/api/v1/conversations", json={})).json()["id"]
        async with live.session_factory() as session:
            message = Message(
                id=uuid.uuid4(),
                workspace_id=live.workspace_id,
                conversation_id=uuid.UUID(conversation_id),
                position=0,
                role=MessageRole.USER,
                content="still answering",
            )
            session.add(message)
            await session.commit()
        pending = await owner.delete(f"/api/v1/conversations/{conversation_id}")
        async with live.session_factory() as session:  # an abandoned turn no longer blocks
            await session.execute(
                update(Message)
                .where(Message.id == message.id)
                .values(created_at=Message.created_at - timedelta(hours=2))
            )
            await session.commit()
        stale = await owner.delete(f"/api/v1/conversations/{conversation_id}")

    assert pending.status_code == 409
    assert stale.status_code == 204


async def test_admin_workspace_search_matches_the_owner_email(live: LiveApp) -> None:
    assert live.owner.email is not None
    async with live.client(None, roles=ADMIN) as admin:
        found = (
            await admin.get("/api/v1/admin/workspaces", params={"search": live.owner.email.upper()})
        ).json()
        missing = (await admin.get("/api/v1/admin/workspaces", params={"search": "nobody@"})).json()
    assert [w["id"] for w in found["items"]] == [str(live.workspace_id)]
    assert missing["items"] == []

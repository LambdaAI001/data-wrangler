"""Renaming and pinning conversations: creator only, pinned first in the list."""

import pytest

from app.db.models import WorkspaceRole
from tests.integration.chat import new_conversation
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_rename_and_pin_reorder_the_list(live: LiveApp) -> None:
    async with live.client(None) as client:
        first = await new_conversation(client)
        await new_conversation(client)  # newer, so it lists first until the other is pinned

        renamed = await client.patch(
            f"/api/v1/conversations/{first}", json={"title": "  Claims review  ", "pinned": True}
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["title"] == "Claims review"
        assert renamed.json()["pinned_at"] is not None

        items = (await client.get("/api/v1/conversations")).json()["items"]
        assert items[0]["id"] == first
        assert items[0]["pinned_at"] is not None

        unpinned = await client.patch(f"/api/v1/conversations/{first}", json={"pinned": False})
        assert unpinned.json()["pinned_at"] is None
        assert unpinned.json()["title"] == "Claims review"  # untouched when not sent

        assert (
            await client.patch(f"/api/v1/conversations/{first}", json={"title": ""})
        ).status_code == 422


async def test_only_the_creator_can_rename(live: LiveApp) -> None:
    admin = await live.add_user(WorkspaceRole.ADMIN, "dana@example.com")
    async with live.client(None) as owner:
        conversation_id = await new_conversation(owner)
    async with live.client(None, as_user=admin) as client:
        response = await client.patch(
            f"/api/v1/conversations/{conversation_id}", json={"title": "Mine now"}
        )
    assert response.status_code == 403

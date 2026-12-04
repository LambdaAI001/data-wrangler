"""The workspace glossary and column descriptions through the API, and into a question."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from app.db.models import WorkspaceRole
from tests.fakes import ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import new_conversation, upload
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

TERM = {"term": "Loss ratio", "definition": "Claims paid / earned premium.", "synonyms": ["LR"]}


async def test_glossary_lifecycle_roles_and_audit(live: LiveApp) -> None:
    viewer = await live.add_user(WorkspaceRole.VIEWER, "vera@example.com")
    member = await live.add_user(WorkspaceRole.MEMBER, "mia@example.com")
    async with live.client(None, as_user=member) as client:
        created = await client.post("/api/v1/glossary", json=TERM)
        duplicate = await client.post("/api/v1/glossary", json={**TERM, "term": "LOSS  RATIO"})
        term_id = created.json()["id"]
        updated = await client.patch(
            f"/api/v1/glossary/{term_id}", json={"synonyms": ["lr", "Claims ratio", "LR"]}
        )
        nulled = await client.patch(f"/api/v1/glossary/{term_id}", json={"definition": None})
    async with live.client(None, as_user=viewer) as client:
        listed = await client.get("/api/v1/glossary")
        viewer_create = await client.post("/api/v1/glossary", json={**TERM, "term": "Churn"})
        viewer_delete = await client.delete(f"/api/v1/glossary/{term_id}")
    async with live.client(None) as owner:
        deleted = await owner.delete(f"/api/v1/glossary/{term_id}")
        missing = await owner.delete(f"/api/v1/glossary/{term_id}")
        audit = (await owner.get(f"/api/v1/workspaces/{live.workspace_id}/audit-events")).text

    assert created.status_code == 201, created.text
    assert created.json()["synonyms"] == ["LR"]
    assert duplicate.status_code == 409
    assert updated.json()["synonyms"] == ["lr", "Claims ratio"]
    assert nulled.status_code == 400
    assert [t["term"] for t in listed.json()] == ["Loss ratio"]
    assert viewer_create.status_code == 403
    assert viewer_delete.status_code == 403
    assert deleted.status_code == 204
    assert missing.status_code == 404
    for action in ("glossary.term_created", "glossary.term_updated", "glossary.term_deleted"):
        assert action in audit
    assert "Claims paid" not in audit  # definitions stay out of the audit log


async def test_column_notes_are_validated_and_saved(live: LiveApp) -> None:
    viewer = await live.add_user(WorkspaceRole.VIEWER, "vera@example.com")
    async with live.client(None) as client:
        dataset_id = await upload(client, live)
        url = f"/api/v1/datasets/{dataset_id}/column-notes"
        saved = await client.put(
            url, json={"notes": {"Household net worth": " KES millions ", "Year": "  "}}
        )
        unknown = await client.put(url, json={"notes": {"Nope": "x"}})
        detail = (await client.get(f"/api/v1/datasets/{dataset_id}")).json()
    async with live.client(None, as_user=viewer) as client:
        refused = await client.put(url, json={"notes": {"Year": "Calendar year"}})

    assert saved.status_code == 200, saved.text
    assert saved.json()["column_notes"] == {"Household net worth": "KES millions"}
    assert unknown.status_code == 400
    assert unknown.json()["error"]["details"] == {"columns": ["Nope"]}
    assert detail["column_notes"] == {"Household net worth": "KES millions"}
    assert refused.status_code == 403


async def test_questions_carry_the_glossary_and_column_notes(live: LiveApp) -> None:
    model = ScriptedChatGenerator(
        [
            tool_call("describe_dataset", dataset="df_balance"),
            tool_call("run_python", code="print(1)"),
            answer("Using your workspace definition of loss ratio: 1."),
        ]
    )
    async with live.client(cast(ChatGenerator, model)) as client:
        dataset_id = await upload(client, live)
        await client.put(
            f"/api/v1/datasets/{dataset_id}/column-notes",
            json={"notes": {"Household net worth": "KES millions"}},
        )
        await client.post("/api/v1/glossary", json=TERM)
        conversation_id = await new_conversation(client, [dataset_id])
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "What is the LR?"},
        )

    assert response.status_code == 200, response.text
    question = model.calls[0][-1].text or ""
    assert "- Loss ratio (also: LR): Claims paid / earned premium." in question
    described = model.calls[1][-1].tool_call_results[0].result
    assert '"column_descriptions": {"Household net worth": "KES millions"}' in described

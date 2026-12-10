"""Small groups: a workspace's minimum, set through the API, hides what the real runner
computes from too few people. Real runner, Postgres and MinIO."""

import pytest

from tests.fakes import answer, tool_call
from tests.integration.chat import ask, new_conversation, scripted, upload
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.anyio, pytest.mark.integration]

# Nairobi: 3 claims, Mombasa: 1. The insured names make the rows about people.
CLAIMS = (
    b"insured_name,region,amount\n"
    b"Jane Wanjiru,Nairobi,100\n"
    b"Peter Otieno,Mombasa,900\n"
    b"Mary Akinyi,Nairobi,250\n"
    b"John Kamau,Nairobi,300\n"
)
MEANS = "print(df_claims.groupby('region')['amount'].mean().to_dict())"


async def _means(live: LiveApp, conversation_id: str) -> str:
    replies = scripted(tool_call("run_python", code=MEANS), answer("Done."))
    async with live.client(replies) as client:
        events = await ask(client, conversation_id, "Mean claim by region?")
    [output] = [data["output"] for event, data in events if event == "tool_result"]
    return str(output)


async def test_the_workspace_minimum_hides_small_groups_from_the_model(live: LiveApp) -> None:
    workspace_url = f"/api/v1/workspaces/{live.workspace_id}"
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
        three = await client.patch(workspace_url, json={"min_group_size": 3})
        too_large = await client.patch(workspace_url, json={"min_group_size": 101})

    assert three.status_code == 200, three.text
    assert three.json()["min_group_size"] == 3
    assert too_large.status_code == 422
    hidden = await _means(live, conversation_id)
    assert hidden.startswith("Small groups: 1 values computed from fewer than 3 rows"), hidden
    assert "'Mombasa': nan" in hidden
    assert "'Nairobi': 216.66" in hidden

    async with live.client(None) as client:
        off = await client.patch(workspace_url, json={"min_group_size": 0})
        events = (await client.get(f"{workspace_url}/audit-events")).json()
    assert off.json()["min_group_size"] == 0
    shown = await _means(live, conversation_id)
    assert "'Mombasa': 900.0" in shown
    assert "Small groups" not in shown
    changes = [e["details"] for e in events if e["action"] == "workspace.updated"]
    assert changes[0] == {"min_group_size": {"from": 3, "to": 0}}


async def test_the_deployment_default_applies_until_a_workspace_sets_one(live: LiveApp) -> None:
    live.settings = live.settings.model_copy(update={"privacy_min_group_size": 5})
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])
        workspaces = (await client.get("/api/v1/workspaces")).json()

    [workspace] = [w for w in workspaces if w["id"] == str(live.workspace_id)]
    assert workspace["min_group_size"] is None
    # The deployment's default (5) is larger than every group here: no mean is shown.
    output = await _means(live, conversation_id)
    assert "'Nairobi': nan" in output
    assert "'Mombasa': nan" in output

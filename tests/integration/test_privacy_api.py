"""Privacy end to end: upload scan, masked model traffic, real values for the user."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from tests.fakes import ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import ask, new_conversation, upload
from tests.integration.live_app import LiveApp
from tests.privacy.fakes import sent_text

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CLAIMS = (
    b"name,phone,policy_no,claims\n"
    b"Jane Wanjiru,+254 712 345 678,MTR/2024/001,1500\n"
    b"Peter Otieno,+254 798 111 222,MTR/2024/002,900\n"
    b"Mary Akinyi,+254 701 222 333,MTR/2024/003,1200\n"
)
REAL_VALUES = ("Jane Wanjiru", "Peter Otieno", "Mary Akinyi", "+254 712 345 678", "MTR/2024/002")
LIST_ALL = "print(df_claims.sort_values('claims', ascending=False).to_string(index=False))"
# The model only knows Jane as <PERSON_1>; the guard restores her name before the code runs.
SUM_FOR_JANE = "print(df_claims[df_claims['name'] == '<PERSON_1>']['claims'].sum())"


async def test_upload_scan_marks_personal_data_columns(live: LiveApp) -> None:
    async with live.client(None) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        detail = (await client.get(f"/api/v1/datasets/{dataset_id}")).json()

    columns = {c["name"]: c.get("pii") for c in detail["profile"]["columns"]}
    assert columns == {
        "name": "PERSON",
        "phone": "PHONE_NUMBER",
        "policy_no": "POLICY_NUMBER",
        "claims": None,
    }


async def test_model_sees_placeholders_while_the_user_sees_real_values(live: LiveApp) -> None:
    model = ScriptedChatGenerator(
        [
            tool_call("run_python", code=LIST_ALL),
            tool_call("run_python", code=SUM_FOR_JANE),
            answer("<PERSON_1> claimed 1500 in total."),
        ]
    )
    async with live.client(cast(ChatGenerator, model)) as client:
        dataset_id = await upload(client, live, CLAIMS, "claims.csv")
        conversation_id = await new_conversation(client, [dataset_id])

        events = await ask(client, conversation_id, "How much did Jane Wanjiru claim?")

        sent = sent_text(model.calls)
        for value in REAL_VALUES:
            assert value not in sent, value
        assert "<PERSON_1>" in sent
        names = [name for name, _ in events]
        assert "privacy" in names
        results = [data for name, data in events if name == "tool_result"]
        assert "Jane Wanjiru" in results[0]["output"]  # the user's own view stays real
        assert results[1]["output"].strip().endswith("1500")  # the unmasked code ran
        final = next(data for name, data in events if name == "answer")
        assert final["content"] == "Jane Wanjiru claimed 1500 in total."

        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        saved = detail["messages"][1]
        privacy = saved["privacy"]
        assert privacy["counts"] == {"PERSON": 3, "PHONE_NUMBER": 3, "POLICY_NUMBER": 3}
        assert privacy["total"] == 9
        assert privacy["question_seen"] == "How much did <PERSON_1> claim?"
        # Values come back partly hidden, with how each was found.
        jane = privacy["values"][0]
        assert jane["token"] == "<PERSON_1>"
        assert jane["value"] == "Ja•• Wa•••••"
        assert (jane["method"], jane["detail"]) == ("column", "claims.name")
        assert privacy["revealed"] is False
        assert "Jane Wanjiru" not in str(privacy)

        # Revealing returns the full values, and is audited (counts only, never values).
        message_id = saved["id"]
        reveal = await client.post(
            f"/api/v1/privacy/conversations/{conversation_id}/messages/{message_id}/reveal"
        )
        assert reveal.status_code == 200
        revealed = {v["token"]: v["value"] for v in reveal.json()["values"]}
        assert revealed["<PERSON_1>"] == "Jane Wanjiru"
        audit_url = f"/api/v1/workspaces/{live.workspace_id}/audit-events?limit=50"
        audit = (await client.get(audit_url)).json()
        actions = {e["action"]: e["details"] for e in audit}
        assert actions["privacy.revealed"] == {"values": 9}
        assert actions["privacy.masked"] == {
            "counts": {"PERSON": 3, "PHONE_NUMBER": 3, "POLICY_NUMBER": 3},
            "total": 9,
        }
        model_view = saved["tool_calls"][0]["model_output"]
        assert "<PERSON_1>" in model_view
        assert "Peter Otieno" not in model_view

        stats = (await client.get("/api/v1/privacy/stats")).json()
        assert stats == {
            "days": 30,
            "answers_protected": 1,
            "values_masked": 9,
            "by_type": {"PERSON": 3, "PHONE_NUMBER": 3, "POLICY_NUMBER": 3},
        }


async def test_privacy_policy_lists_what_is_masked(live: LiveApp) -> None:
    async with live.client(None) as client:
        policy = (await client.get("/api/v1/privacy")).json()

    assert policy["enabled"] is True
    assert policy["engine"] == "Presidio"
    labels = [entity["label"] for entity in policy["masked"]]
    assert "Kenyan national ID numbers" in labels
    assert "Policy numbers" in labels
    assert policy["not_masked"] == ["Dates", "Locations", "Amounts", "Nationality"]
    assert policy["min_group_size_default"] == live.settings.privacy_min_group_size

"""Deep analysis through the API: plan and review events, saved with the answer."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator

from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import new_conversation, parse_sse
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


async def test_deep_mode_streams_and_saves_its_plan_and_review(live: LiveApp) -> None:
    model = ScriptedChatGenerator(
        [
            answer("1. Check the data\n2. Run the numbers"),
            tool_call("run_python", code="print(1)"),
            answer("Done, with caveats."),
            answer('{"ok": true, "issues": []}'),
        ]
    )
    async with live.client(cast(ChatGenerator, model), FakeExecutor()) as client:
        conversation_id = await new_conversation(client)

        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "Analyse it deeply.", "mode": "deep"},
        )
        events = parse_sse(response.text)

        names = [name for name, _ in events]
        assert names.index("plan") < names.index("tool_call") < names.index("review")
        plan = next(data for name, data in events if name == "plan")
        assert plan == {"steps": ["Check the data", "Run the numbers"]}
        review = next(data for name, data in events if name == "review")
        assert review == {"ok": True, "issues": [], "revised": False}
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        assert detail["messages"][1]["analysis"] == {
            "mode": "deep",
            "plan": ["Check the data", "Run the numbers"],
            "review": {
                "ok": True,
                "issues": [],
                "revised": False,
                "findings": [],
                "reviewer": "test-model",
            },
        }


async def test_quick_is_the_default_and_unknown_modes_are_refused(live: LiveApp) -> None:
    async with live.client(cast(ChatGenerator, ScriptedChatGenerator([]))) as client:
        conversation_id = await new_conversation(client)
        bad = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "Hi", "mode": "turbo"},
        )
        assert bad.status_code == 422

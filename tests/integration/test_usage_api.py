"""Cost recording, budgets and usage reports, through the API with a real worker."""

from datetime import UTC, datetime
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage

from app.core.config import ModelPrice
from app.db.models import WorkspaceRole
from tests.fakes import FakeExecutor, ScriptedChatGenerator, answer, tool_call
from tests.integration.chat import parse_sse
from tests.integration.live_app import LiveApp

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

# Each scripted turn below uses 10+5 then 20+7 tokens: 42 in total.
PRICES = {"test-model": ModelPrice(input_per_million=2.0, output_per_million=6.0)}


def _turns(count: int) -> ChatGenerator:
    script: list[Any] = []
    for n in range(count):
        script += [tool_call("run_python", code=f"print({n})"), answer(f"Answer {n}.")]
    return cast(ChatGenerator, ScriptedChatGenerator(script))


async def test_answers_record_their_estimated_cost(live: LiveApp) -> None:
    live.settings = live.settings.model_copy(update={"llm_prices": PRICES})
    async with live.client(_turns(1), FakeExecutor()) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Q?"}
        )
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()

    final = dict(parse_sse(response.text))["answer"]
    # 30 prompt tokens at $2/M plus 12 completion tokens at $6/M.
    assert final["cost_usd"] == pytest.approx(0.000132)
    assert detail["messages"][1]["cost_usd"] == "0.000132"


async def test_cached_prompt_tokens_are_recorded_priced_and_reported(live: LiveApp) -> None:
    cheap_cache = ModelPrice(
        input_per_million=2.0, output_per_million=6.0, cached_input_per_million=0.2
    )
    live.settings = live.settings.model_copy(update={"llm_prices": {"test-model": cheap_cache}})
    # An Anthropic-style report: 1,000 prompt tokens, 800 of them read from the cache.
    cached = ChatMessage.from_assistant(
        "Done.",
        meta={
            "model": "test-model",
            "usage": {
                "prompt_tokens": 1_000,
                "completion_tokens": 10,
                "cache_read_input_tokens": 800,
            },
        },
    )
    generator = cast(ChatGenerator, ScriptedChatGenerator([cached]))
    async with live.client(generator, FakeExecutor()) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
        await client.post(
            f"/api/v1/conversations/{conversation_id}/messages", json={"content": "Hi"}
        )
        detail = (await client.get(f"/api/v1/conversations/{conversation_id}")).json()
        report = (await client.get(f"/api/v1/workspaces/{live.workspace_id}/usage")).json()

    message = detail["messages"][1]
    assert (message["prompt_tokens"], message["cached_prompt_tokens"]) == (1_000, 800)
    # 200 uncached at $2/M + 800 cached at $0.2/M + 10 completion at $6/M.
    assert message["cost_usd"] == "0.000620"
    assert report["total"]["cached_prompt_tokens"] == 800


async def test_monthly_budget_stops_new_questions(live: LiveApp) -> None:
    admin = await live.add_user(WorkspaceRole.ADMIN, "ada@example.com")
    workspace_url = f"/api/v1/workspaces/{live.workspace_id}"
    async with live.client(None, as_user=admin) as client:
        not_owner = await client.patch(workspace_url, json={"monthly_token_budget": 10})

    async with live.client(_turns(2), FakeExecutor()) as client:
        budget = await client.patch(workspace_url, json={"monthly_token_budget": 40})
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
        url = f"/api/v1/conversations/{conversation_id}/messages"
        first = await client.post(url, json={"content": "First?"})  # uses 42 of 40
        refused = await client.post(url, json={"content": "Second?"})
        cleared = await client.patch(workspace_url, json={"monthly_token_budget": None})
        allowed = await client.post(url, json={"content": "Third?"})

    assert not_owner.status_code == 403
    assert budget.json()["monthly_token_budget"] == 40
    assert first.status_code == 200
    assert refused.status_code == 429
    error = refused.json()["error"]
    assert error["code"] == "budget_exceeded"
    assert error["details"] == {"used_tokens": 42, "monthly_token_budget": 40}
    assert int(refused.headers["retry-after"]) > 0
    assert cleared.json()["monthly_token_budget"] is None
    assert allowed.status_code == 200


async def test_usage_report_groups_answers(live: LiveApp) -> None:
    live.settings = live.settings.model_copy(update={"llm_prices": PRICES})
    member = await live.add_user(WorkspaceRole.MEMBER, "mia@example.com")
    async with live.client(_turns(2), FakeExecutor()) as client:
        conversation_id = (await client.post("/api/v1/conversations", json={})).json()["id"]
        for question in ("One?", "Two?"):
            await client.post(
                f"/api/v1/conversations/{conversation_id}/messages", json={"content": question}
            )
        url = f"/api/v1/workspaces/{live.workspace_id}/usage"
        by_model = (await client.get(url, params={"group_by": "model"})).json()
        by_user = (await client.get(url, params={"group_by": "user"})).json()
        by_day = (await client.get(url)).json()
    async with live.client(None, as_user=member) as client:
        forbidden = await client.get(url)

    assert by_model["total"]["answers"] == 2
    assert by_model["total"]["prompt_tokens"] == 60
    assert by_model["total"]["completion_tokens"] == 24
    assert float(by_model["total"]["cost_usd"]) == pytest.approx(0.000264)
    assert [(g["key"], g["answers"]) for g in by_model["groups"]] == [("test-model", 2)]
    assert [g["key"] for g in by_user["groups"]] == [str(live.owner.id)]
    assert [g["key"] for g in by_day["groups"]] == [datetime.now(UTC).date().isoformat()]
    assert by_day["used_this_month"] == 84
    assert forbidden.status_code == 403

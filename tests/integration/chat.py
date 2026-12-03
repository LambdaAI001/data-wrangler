"""Shared helpers for conversation integration tests: scripted turns and SSE parsing."""

import json
from typing import Any, cast

from haystack.components.generators.chat.types import ChatGenerator
from httpx import AsyncClient

from tests.fakes import ScriptedChatGenerator, answer, tool_call
from tests.integration.live_app import LiveApp

CSV = b"Year,Household net worth\n2007,949278\n2025,2616621\n2026,..\n"
CHART_CODE = """\
values = pd.to_numeric(df_balance['Household net worth'], errors='coerce')
print(int(values.max()))
plt.plot(df_balance['Year'], values)
plt.title('Net worth')"""


def scripted(*replies: Any) -> ChatGenerator:
    return cast(ChatGenerator, ScriptedChatGenerator(list(replies)))


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.strip().split("\n\n"):
        lines = [line for line in block.split("\n") if not line.startswith(":")]
        if not lines:
            continue
        name = lines[0].removeprefix("event: ")
        data = json.loads(lines[1].removeprefix("data: "))
        events.append((name, data))
    return events


async def upload(
    client: AsyncClient, live: LiveApp, data: bytes = CSV, filename: str = "balance.csv"
) -> str:
    """Upload and process a dataset (processing runs in a worker)."""
    response = await client.post("/api/v1/datasets", files={"file": (filename, data, "text/csv")})
    assert response.status_code == 202, response.text
    await live.run_jobs()
    dataset_id: str = response.json()["datasets"][0]["id"]
    return dataset_id


async def new_conversation(client: AsyncClient, dataset_ids: list[str] | None = None) -> str:
    response = await client.post("/api/v1/conversations", json={"dataset_ids": dataset_ids or []})
    assert response.status_code == 201, response.text
    conversation_id: str = response.json()["id"]
    return conversation_id


async def ask(
    client: AsyncClient, conversation_id: str, content: str
) -> list[tuple[str, dict[str, Any]]]:
    response = await client.post(
        f"/api/v1/conversations/{conversation_id}/messages", json={"content": content}
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    return parse_sse(response.text)


def answered(text: str) -> ChatGenerator:
    """A turn that runs code once, then answers (so no verification follow-up is needed)."""
    return scripted(tool_call("run_python", code="print(1)"), answer(text))

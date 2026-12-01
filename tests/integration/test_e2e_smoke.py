"""End-to-end smoke test against the real NVIDIA API.

Skipped unless both are set:
- ``BELLA_NVIDIA_API_KEY``: a NIM API key (this test spends real tokens);
- ``BELLA_E2E_BALANCE_SHEET_CSV``: path to Stats NZ "annual-balance-sheets-2007-2025-
  provisional.csv".

Run with: ``uv run pytest -m e2e`` (Postgres and MinIO must be running).
"""

import os
import re
from pathlib import Path

import anyio
import pytest
from pydantic import SecretStr

from app.agent.llm import build_chat_generator
from tests.integration.conftest import LiveApp
from tests.integration.test_conversations_api import parse_sse

API_KEY = os.environ.get("BELLA_NVIDIA_API_KEY")
CSV_PATH = os.environ.get("BELLA_E2E_BALANCE_SHEET_CSV")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.e2e,
    pytest.mark.anyio,
    pytest.mark.skipif(
        not API_KEY or not CSV_PATH,
        reason="needs BELLA_NVIDIA_API_KEY and BELLA_E2E_BALANCE_SHEET_CSV",
    ),
]


def _digits(text: str) -> str:
    """Drop digit-group separators: NZ$949,278m becomes NZ$949278m."""
    return re.sub(r"(?<=\d)[,\s](?=\d{3})", "", text)  # \s includes U+202F


async def test_household_net_worth_2007_and_2025(live: LiveApp) -> None:
    assert API_KEY is not None
    assert CSV_PATH is not None
    settings = live.settings.model_copy(update={"nvidia_api_key": SecretStr(API_KEY)})
    live.settings = settings
    generator = build_chat_generator(settings)

    data = await anyio.Path(CSV_PATH).read_bytes()

    async with live.client(generator) as client:
        upload = await client.post(
            "/api/v1/datasets", files={"file": (Path(CSV_PATH).name, data, "text/csv")}
        )
        assert upload.status_code == 202, upload.text
        await live.run_jobs()
        conversation = await client.post("/api/v1/conversations", json={})
        conversation_id = conversation.json()["id"]

        response = await client.post(
            f"/api/v1/conversations/{conversation_id}/messages",
            json={"content": "What was household net worth in 2007 and 2025?"},
            timeout=settings.agent_run_timeout_s,
        )

    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert "answer" in names, events[-3:]
    final = dict(events)["answer"]
    content = _digits(final["content"])

    assert final["verified"] is True
    assert "run_python" in [data["tool"] for name, data in events if name == "tool_call"]
    # Households sector closing balance net worth, NZ$ millions (Stats NZ).
    assert "949278" in content
    assert "2616621" in content

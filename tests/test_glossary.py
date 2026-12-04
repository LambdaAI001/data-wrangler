"""The workspace glossary and column descriptions, as the agent receives them."""

import json
import uuid
from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatRole

from app.agent.events import AgentEvent, ToolResultEvent
from app.agent.glossary import GlossaryEntry, glossary_context, mentions, with_glossary
from app.agent.service import AgentService
from app.core.config import Settings
from app.db.models import Artifact
from app.executor import ArtifactFile, ExecutionResult
from app.services.glossary import clean_synonyms
from tests.fakes import (
    FakeExecutor,
    FakeStorage,
    ScriptedChatGenerator,
    answer,
    make_dataset,
    tool_call,
)
from tests.privacy.fakes import FakeDetector, sent_text

pytestmark = pytest.mark.anyio

LOSS_RATIO = GlossaryEntry("Loss ratio", "Claims paid / earned premium.", ["LR"])
ACTIVE = GlossaryEntry("Active customer", "Bought in the last 90 days.")
CHURN = GlossaryEntry("Churn", "No purchase for 180 days.")


def test_terms_and_synonyms_match_whole_words_in_any_case() -> None:
    assert mentions(LOSS_RATIO, "What is the LOSS RATIO by branch?")
    assert mentions(LOSS_RATIO, "Show LR, please")
    assert not mentions(LOSS_RATIO, "Show the LRA codes")
    assert not mentions(CHURN, "churned accounts")


def test_terms_the_question_uses_come_first() -> None:
    block = glossary_context([ACTIVE, CHURN, LOSS_RATIO], "Loss ratio by year?", 10_000)
    lines = block.splitlines()
    assert lines[0] == "- Loss ratio (also: LR): Claims paid / earned premium."
    assert lines[1:] == [
        "- Active customer: Bought in the last 90 days.",
        "- Churn: No purchase for 180 days.",
    ]


def test_the_glossary_is_capped_and_says_what_it_left_out() -> None:
    first = "- Loss ratio (also: LR): Claims paid / earned premium."
    block = glossary_context([ACTIVE, CHURN, LOSS_RATIO], "LR?", len(first) + 1)
    assert block == f"{first}\n(2 more terms not shown: they did not fit.)"
    assert glossary_context([], "LR?", 10_000) == ""
    assert glossary_context([LOSS_RATIO], "LR?", 0) == ""


def test_the_question_carries_the_glossary() -> None:
    assert with_glossary("Why?", "") == "Why?"
    asked = with_glossary("Why?", "- Churn: No purchase for 180 days.")
    assert asked.startswith("Why?\n\nWorkspace glossary")
    assert asked.endswith("- Churn: No purchase for 180 days.")


def test_synonyms_are_cleaned() -> None:
    assert clean_synonyms("Loss ratio", [" LR ", "lr", "loss  RATIO", "", "Claims ratio"]) == [
        "LR",
        "Claims ratio",
    ]


async def test_the_agent_gets_definitions_in_the_masked_message_and_column_notes(
    settings: Settings,
) -> None:
    generator = ScriptedChatGenerator(
        [
            tool_call("describe_dataset", dataset="df_claims"),
            tool_call("run_python", code="print(0.62)"),
            answer("Using your workspace definition of loss ratio, it is 0.62."),
        ]
    )
    storage = FakeStorage()
    storage.objects["claims.parquet"] = b"PAR1"
    dataset = make_dataset("Claims", "claims.parquet")
    dataset.column_notes = {"net_worth": "Net worth in KES thousands"}
    events: list[AgentEvent] = []
    service = AgentService(
        settings,
        cast(ChatGenerator, generator),
        FakeExecutor(ExecutionResult(stdout="0.62\n")),
        storage,
    )

    async def record(file: ArtifactFile) -> Artifact:
        return Artifact(id=uuid.uuid4(), filename=file.filename, content_type=file.content_type)

    async def emit(event: AgentEvent) -> None:
        events.append(event)

    await service.answer(
        "What is our loss ratio?",
        history=[],
        datasets=[dataset],
        record_artifact=record,
        emit=emit,
        glossary=[LOSS_RATIO, CHURN],
    )

    first_call = generator.calls[0]
    system = [m for m in first_call if m.is_from(ChatRole.SYSTEM)]
    assert all("Claims paid / earned premium" not in (m.text or "") for m in system)
    question = first_call[-1]
    assert question.is_from(ChatRole.USER)
    assert "- Loss ratio (also: LR): Claims paid / earned premium." in (question.text or "")
    described: dict[str, Any] = json.loads(
        next(e.output for e in events if isinstance(e, ToolResultEvent))
    )
    assert described["column_descriptions"] == {"net_worth": "Net worth in KES thousands"}


async def test_personal_data_in_a_definition_is_masked(settings: Settings) -> None:
    generator = ScriptedChatGenerator(
        [tool_call("run_python", code="print(3)"), answer("Jane's book has 3 accounts.")]
    )
    service = AgentService(
        settings.model_copy(update={"privacy_enabled": True}),
        cast(ChatGenerator, generator),
        FakeExecutor(ExecutionResult(stdout="3\n")),
        FakeStorage(),
        detector=FakeDetector(),
    )

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError("no charts expected")

    async def ignore(event: AgentEvent) -> None:
        return None

    await service.answer(
        "How big is the key book?",
        history=[],
        datasets=[],
        record_artifact=record,
        emit=ignore,
        glossary=[GlossaryEntry("Key book", "Accounts managed by Jane Wanjiru.")],
    )

    sent = sent_text(generator.calls)
    assert "Key book" in sent
    assert "Jane Wanjiru" not in sent

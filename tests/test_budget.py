"""ContextBudget: shortening old tool outputs in jumps, keeping the prompt prefix stable."""

from typing import Any, cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage, ToolCall
from pydantic import SecretStr, ValidationError

from app.agent.budget import ContextBudget, shortened
from app.core.config import Environment, Settings
from tests.fakes import ScriptedChatGenerator

pytestmark = pytest.mark.anyio

OUTPUT_CHARS = 7_000  # about 2,000 tokens at the initial 3.5 characters per token


def reply(prompt_tokens: int | None = None) -> ChatMessage:
    meta: dict[str, Any] = {"model": "test-model"}
    if prompt_tokens is not None:
        meta["usage"] = {"prompt_tokens": prompt_tokens, "completion_tokens": 1}
    return ChatMessage.from_assistant("ok", meta=meta)


def step(number: int, chars: int = OUTPUT_CHARS) -> list[ChatMessage]:
    """One tool call and its output; outputs differ so each is recognisable."""
    call = ToolCall(tool_name="run_python", arguments={"code": f"step {number}"}, id=f"c{number}")
    output = f"output {number} " + "x" * chars
    return [
        ChatMessage.from_assistant(tool_calls=[call]),
        ChatMessage.from_tool(output, origin=call),
    ]


def conversation(steps: int) -> list[ChatMessage]:
    messages = [ChatMessage.from_system("system"), ChatMessage.from_user("question")]
    for number in range(steps):
        messages += step(number)
    return messages


def budget_over(model: ScriptedChatGenerator, **limits: int) -> ContextBudget:
    return ContextBudget(cast(ChatGenerator, model), **{"high_tokens": 10_000, **limits})


def outputs(messages: list[ChatMessage]) -> list[str]:
    return [str(r.result) for m in messages if (r := m.tool_call_result) is not None]


async def test_under_the_budget_nothing_changes() -> None:
    model = ScriptedChatGenerator([reply()])
    budget = budget_over(model, low_tokens=6_000)
    messages = conversation(3)  # about 6,000 tokens

    await budget.run_async(messages=messages)

    assert model.calls == [messages]
    assert budget.jumps == 0


async def test_past_the_budget_the_oldest_outputs_are_shortened_to_the_low_mark() -> None:
    model = ScriptedChatGenerator([reply()])
    budget = budget_over(model, low_tokens=9_000, keep_recent=2)
    messages = conversation(8)  # about 16,000 tokens; shortening one saves about 1,500

    await budget.run_async(messages=messages)

    sent = outputs(model.calls[0])
    full = outputs(messages)
    kept = [s == f for s, f in zip(sent, full, strict=True)]
    # Oldest first, until the estimate is under 9,000 tokens; the latest two are kept whole.
    assert kept == [False, False, False, False, False, True, True, True]
    assert all("characters of this earlier output were removed" in s for s in sent[:5])
    assert budget.jumps == 1


async def test_the_latest_outputs_are_never_shortened() -> None:
    model = ScriptedChatGenerator([reply()])
    budget = budget_over(model, low_tokens=1_000, keep_recent=2)
    messages = conversation(6)

    await budget.run_async(messages=messages)

    sent = outputs(model.calls[0])
    assert sent[-2:] == outputs(messages)[-2:]  # even though still over the low mark


async def test_between_jumps_the_prompt_prefix_stays_byte_identical() -> None:
    model = ScriptedChatGenerator([reply() for _ in range(4)])
    budget = budget_over(model, low_tokens=6_000)
    messages = conversation(6)

    for number in range(6, 10):  # four more steps, each re-sending everything so far
        await budget.run_async(messages=messages)
        messages = messages + step(number, chars=200)

    first, *later = model.calls
    for call in later:
        assert call[: len(first)] == first  # the cache's prefix is untouched
    assert budget.jumps == 1


async def test_the_next_jump_comes_only_when_the_prompt_grows_past_the_mark_again() -> None:
    model = ScriptedChatGenerator([reply() for _ in range(8)])
    budget = budget_over(model, low_tokens=6_000)
    messages = conversation(6)

    jumps = []
    for number in range(6, 14):
        await budget.run_async(messages=messages)
        jumps.append(budget.jumps)
        messages = messages + step(number)

    # One jump at the start, then room for a couple of steps before the next.
    assert jumps[0] == 1
    assert jumps[-1] > 1
    assert jumps.count(jumps[0]) > 1


async def test_the_estimate_follows_what_the_provider_bills() -> None:
    # The provider bills twice the initial guess: the second call is over the budget.
    messages = conversation(3)  # about 6,000 tokens by the initial guess
    model = ScriptedChatGenerator([reply(prompt_tokens=12_000), reply()])
    budget = budget_over(model, low_tokens=6_000)

    await budget.run_async(messages=messages)
    await budget.run_async(messages=messages)

    assert model.calls[0] == messages
    assert model.calls[1] != messages
    assert budget.jumps == 1


async def test_other_arguments_reach_the_model() -> None:
    model = ScriptedChatGenerator([reply()])
    budget = budget_over(model, low_tokens=6_000)

    await budget.run_async(messages=conversation(1), generation_kwargs={"cache_key": "k"})

    assert model.generation_kwargs == [{"cache_key": "k"}]


def test_shortening_is_deterministic_and_leaves_short_text_alone() -> None:
    text = "head " + "y" * 5_000 + " tail"

    assert shortened(text) == shortened(text)
    assert shortened(text).startswith("head ")
    assert shortened(text).endswith(" tail")
    assert len(shortened(text)) < 2_000
    assert shortened("short") == "short"


def test_the_budget_needs_a_range() -> None:
    model = cast(ChatGenerator, ScriptedChatGenerator([]))
    with pytest.raises(ValueError, match="low_tokens < high_tokens"):
        ContextBudget(model, high_tokens=1_000, low_tokens=1_000)


def test_settings_reject_a_low_mark_above_the_high_one() -> None:
    def settings(**values: int) -> Settings:
        return Settings(
            _env_file=None,
            environment=Environment.TEST,
            database_url=SecretStr("postgresql+asyncpg://u:p@localhost/db"),
            redis_url=SecretStr("redis://localhost:6379/0"),
            storage_access_key=SecretStr("test"),
            storage_secret_key=SecretStr("test"),
            **values,  # type: ignore[arg-type]
        )

    with pytest.raises(ValidationError, match="LOW_TOKENS"):
        settings(agent_context_high_tokens=10_000, agent_context_low_tokens=20_000)
    assert settings(agent_context_high_tokens=0).agent_context_high_tokens == 0  # off

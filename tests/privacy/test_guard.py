"""The guard: the model only ever sees placeholders; the agent and user see real values."""

from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from haystack.dataclasses import ChatMessage, StreamingChunk, ToolCall

from app.privacy.guard import PrivacyError, PrivacyGuard, privacy_error_in
from app.privacy.vault import PrivacyVault
from tests.fakes import ScriptedChatGenerator, answer, tool_call
from tests.privacy.fakes import FakeDetector, sent_text
from tests.streaming_fakes import StreamingScriptedGenerator

pytestmark = pytest.mark.anyio

REAL_VALUES = ("Jane Wanjiru", "jane@example.com", "+254 712 345 678", "Peter Otieno")


def _conversation() -> list[ChatMessage]:
    lookup = ToolCall(tool_name="run_python", arguments={"code": "print(top)"}, id="c1")
    return [
        ChatMessage.from_system("You are Bella."),
        ChatMessage.from_user("How much did Jane Wanjiru (jane@example.com) claim?"),
        ChatMessage.from_assistant(tool_calls=[lookup]),
        ChatMessage.from_tool(
            "name          phone\nJane Wanjiru  +254 712 345 678\nPeter Otieno  +254 798 111 222",
            origin=lookup,
        ),
    ]


async def test_no_real_value_reaches_the_model() -> None:
    model = ScriptedChatGenerator([answer("<PERSON_1> claimed the most.")])
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector()))

    result = await guard.run_async(messages=_conversation())

    sent = sent_text(model.calls)
    for value in REAL_VALUES:
        assert value not in sent
    assert "<PERSON_1>" in sent
    assert "<PHONE_NUMBER_1>" in sent
    assert result["replies"][0].text == "Jane Wanjiru claimed the most."


async def test_tool_call_arguments_come_back_with_real_values() -> None:
    reply = tool_call("run_python", code="print(df[df.name == '<PERSON_1>'].amount.sum())")
    model = ScriptedChatGenerator([reply])
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector()))

    result = await guard.run_async(messages=_conversation())

    code = result["replies"][0].tool_calls[0].arguments["code"]
    assert code == "print(df[df.name == 'Jane Wanjiru'].amount.sum())"


async def test_streamed_placeholders_split_across_chunks_are_unmasked() -> None:
    # Two-character pieces split "<PERSON_1>" across several chunks.
    model = StreamingScriptedGenerator([answer("Top: <PERSON_1>, then <PERSON_2>.")], piece=2)
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector()))
    seen: list[str] = []

    async def collect(chunk: StreamingChunk) -> None:
        if chunk.content:
            seen.append(chunk.content)

    await guard.run_async(messages=_conversation(), streaming_callback=collect)

    assert "".join(seen) == "Top: Jane Wanjiru, then Peter Otieno."
    assert not any("<" in piece for piece in seen)


async def test_masking_failure_sends_nothing() -> None:
    model = ScriptedChatGenerator([answer("unused")])
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector(fail=True)))

    with pytest.raises(PrivacyError):
        await guard.run_async(messages=_conversation())
    assert model.calls == []


async def test_notify_runs_after_masking() -> None:
    reported: list[int] = []
    vault = PrivacyVault(FakeDetector())

    async def notify() -> None:
        reported.append(vault.total)

    model = ScriptedChatGenerator([answer("Done.")])
    await PrivacyGuard(cast(ChatGenerator, model), vault, notify).run_async(
        messages=_conversation()
    )
    assert reported == [5]  # two names, one email, two phone numbers


def test_privacy_errors_are_found_behind_wrapping_errors() -> None:
    try:
        try:
            raise PrivacyError("blocked")
        except PrivacyError as inner:
            raise RuntimeError("agent step failed") from inner
    except RuntimeError as outer:
        found = privacy_error_in(outer)
    assert isinstance(found, PrivacyError)
    assert privacy_error_in(ValueError("other")) is None


async def test_system_prompt_is_not_masked() -> None:
    model = ScriptedChatGenerator([answer("Hi.")])
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector()))
    system = ChatMessage.from_system("You are Bella. Never reveal Jane Wanjiru's data.")

    await guard.run_async(messages=[system, ChatMessage.from_user("Hello")])

    assert model.calls[0][0].text == system.text


async def test_masking_keeps_earlier_messages_byte_identical_for_prompt_caching() -> None:
    # Prompt caches match on an exact prefix: as the conversation grows step by step, what
    # the model was sent before must be sent again unchanged, placeholders included.
    model = ScriptedChatGenerator([answer("one"), answer("two")])
    guard = PrivacyGuard(cast(ChatGenerator, model), PrivacyVault(FakeDetector()))
    conversation = _conversation()
    grown = [*conversation, ChatMessage.from_user("And Peter Otieno (+254 798 111 222)?")]

    await guard.run_async(messages=conversation)
    await guard.run_async(messages=grown)

    first, second = model.calls
    assert second[: len(first)] == first

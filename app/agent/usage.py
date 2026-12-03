"""Token usage of model calls, read the same way whatever the call was."""

from dataclasses import dataclass
from typing import Any

from haystack.dataclasses import ChatMessage


@dataclass(frozen=True, slots=True)
class TokenUsage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @classmethod
    def of_agent_result(cls, result: dict[str, Any]) -> "TokenUsage":
        """Usage summed over an Agent run (Haystack reports it as ``token_usage``)."""
        return cls.of_mapping(result.get("token_usage"))

    @classmethod
    def of_replies(cls, replies: list[ChatMessage]) -> "TokenUsage":
        """Usage of one chat generator call (each reply's ``meta["usage"]``)."""
        total = cls()
        for reply in replies:
            total = total + cls.of_mapping(reply.meta.get("usage"))
        return total

    @classmethod
    def of_mapping(cls, usage: Any) -> "TokenUsage":
        if not isinstance(usage, dict):
            return cls()
        return cls(_int(usage.get("prompt_tokens")), _int(usage.get("completion_tokens")))

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
        )


def _int(value: Any) -> int:
    return value if isinstance(value, int) and value > 0 else 0

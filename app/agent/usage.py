"""Token usage of model calls, read the same way whatever the call or provider was.

Every provider reports ``prompt_tokens`` as the whole prompt, cached part included (the
Anthropic integration adds its cache fields into it). The cached part is reported under a
different name by each provider:

- Anthropic: ``cache_read_input_tokens`` (read) and ``cache_creation_input_tokens``
  (written; priced above normal input).
- OpenAI, Azure OpenAI and OpenAI-compatible APIs: ``prompt_tokens_details.cached_tokens``
  and, on models that charge for writes, ``prompt_tokens_details.cache_write_tokens``.
- Gemini: ``cached_content_token_count`` (implicit caching has no write charge).

Output is reported differently too. OpenAI's ``completion_tokens`` and Anthropic's output
already include reasoning, but Gemini reports its thinking apart, as
``thoughts_token_count``, and bills it as output: it is added to ``completion_tokens``, or
costs and budgets would count only the visible answer.

Haystack's Agent sums usage across steps key by key, nested keys included, so the same
reading works for one call and for a whole run.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from haystack.dataclasses import ChatMessage


@dataclass(frozen=True, slots=True)
class TokenUsage:
    prompt_tokens: int = 0
    """The whole prompt, including the cached and cache-written parts."""
    completion_tokens: int = 0
    """Output billed, reasoning included."""
    cached_prompt_tokens: int = 0
    """Part of ``prompt_tokens`` read from the provider's prompt cache (billed far lower)."""
    cache_write_tokens: int = 0
    """Part of ``prompt_tokens`` written to the cache (billed higher by some providers)."""

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def uncached_prompt_tokens(self) -> int:
        """Prompt tokens billed at the normal input price."""
        return max(self.prompt_tokens - self.cached_prompt_tokens - self.cache_write_tokens, 0)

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
        if not isinstance(usage, Mapping):
            return cls()
        details = usage.get("prompt_tokens_details")
        details = details if isinstance(details, Mapping) else {}
        prompt = _int(usage.get("prompt_tokens"))
        cached = (
            _int(usage.get("cache_read_input_tokens"))
            + _int(details.get("cached_tokens"))
            + _int(usage.get("cached_content_token_count"))
        )
        written = _int(usage.get("cache_creation_input_tokens")) + _int(
            details.get("cache_write_tokens")
        )
        # Never more cached than prompted, whatever a provider reports.
        cached = min(cached, prompt)
        written = min(written, prompt - cached)
        completion = _int(usage.get("completion_tokens")) + _int(usage.get("thoughts_token_count"))
        return cls(prompt, completion, cached, written)

    def __add__(self, other: "TokenUsage") -> "TokenUsage":
        return TokenUsage(
            self.prompt_tokens + other.prompt_tokens,
            self.completion_tokens + other.completion_tokens,
            self.cached_prompt_tokens + other.cached_prompt_tokens,
            self.cache_write_tokens + other.cache_write_tokens,
        )


def _int(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def add_usage(first: Any, second: Any) -> dict[str, Any]:
    """Two usage mappings (Haystack's ``token_usage``) summed key by key, nested ones too;
    numbers add, anything else keeps the latest value."""
    total: dict[str, Any] = dict(first) if isinstance(first, Mapping) else {}
    if not isinstance(second, Mapping):
        return total
    for key, value in second.items():
        earlier = total.get(key)
        if isinstance(value, Mapping):
            total[key] = add_usage(earlier, value)
        elif (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and isinstance(earlier, int | float)
            and not isinstance(earlier, bool)
        ):
            total[key] = earlier + value
        else:
            total[key] = value
    return total

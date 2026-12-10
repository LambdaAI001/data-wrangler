"""Cost estimates from configured prices."""

from decimal import Decimal

import pytest

from app.agent.usage import TokenUsage
from app.auth.permissions import Permission, has_permission
from app.core.config import ModelPrice, Settings
from app.db.models import WorkspaceRole
from app.services.usage import estimate_cost


def test_cost_uses_the_models_price(settings: Settings) -> None:
    priced = settings.model_copy(
        update={"llm_prices": {"m": ModelPrice(input_per_million=2, output_per_million=6)}}
    )

    assert estimate_cost(priced, "m", TokenUsage(1_000_000, 500_000)) == Decimal("5.000000")
    assert estimate_cost(priced, "m", TokenUsage(1, 1)) == Decimal("0.000008")


def test_unpriced_models_have_no_cost(settings: Settings) -> None:
    assert estimate_cost(settings, "unknown/model", TokenUsage(1_000, 1_000)) is None
    assert estimate_cost(settings, None, TokenUsage(1_000, 1_000)) is None


def test_cached_and_cache_written_tokens_use_their_own_prices(settings: Settings) -> None:
    price = ModelPrice(
        input_per_million=4,
        output_per_million=20,
        cached_input_per_million=0.4,
        cache_write_per_million=5,
    )
    priced = settings.model_copy(update={"llm_prices": {"m": price}})
    # 1M prompt tokens: 600k read from cache, 100k written, 300k uncached.
    usage = TokenUsage(1_000_000, 100_000, cached_prompt_tokens=600_000, cache_write_tokens=100_000)

    # 0.3 * 4 + 0.6 * 0.4 + 0.1 * 5 + 0.1 * 20
    assert estimate_cost(priced, "m", usage) == Decimal("3.940000")


def test_cache_prices_default_to_the_input_price_never_under_reporting(
    settings: Settings,
) -> None:
    priced = settings.model_copy(
        update={"llm_prices": {"m": ModelPrice(input_per_million=2, output_per_million=6)}}
    )
    cached = TokenUsage(1_000_000, 0, cached_prompt_tokens=900_000, cache_write_tokens=100_000)

    assert estimate_cost(priced, "m", cached) == estimate_cost(
        priced, "m", TokenUsage(1_000_000, 0)
    )


@pytest.mark.parametrize(
    ("usage", "expected"),
    [
        pytest.param(
            {
                "prompt_tokens": 5_000,
                "completion_tokens": 200,
                "cache_read_input_tokens": 3_000,
                "cache_creation_input_tokens": 1_500,
            },
            TokenUsage(5_000, 200, 3_000, 1_500),
            id="anthropic",
        ),
        pytest.param(
            {
                "prompt_tokens": 5_000,
                "completion_tokens": 200,
                "prompt_tokens_details": {"cached_tokens": 4_096, "cache_write_tokens": 512},
            },
            TokenUsage(5_000, 200, 4_096, 512),
            id="openai-azure",
        ),
        pytest.param(
            {"prompt_tokens": 9_000, "completion_tokens": 100, "cached_content_token_count": 8_192},
            TokenUsage(9_000, 100, 8_192, 0),
            id="gemini",
        ),
        pytest.param(
            # As reported live by gemini-4-hydrogen: total 163 = 56 + 26 + 81 thinking.
            {
                "prompt_tokens": 56,
                "completion_tokens": 26,
                "thoughts_token_count": 81,
                "total_tokens": 163,
                "prompt_tokens_details": [{"modality": "TEXT", "token_count": 56}],
            },
            TokenUsage(56, 107, 0, 0),
            id="gemini-thinking-is-billed-output",
        ),
        pytest.param(
            {"prompt_tokens": 900, "completion_tokens": 50, "prompt_tokens_details": None},
            TokenUsage(900, 50, 0, 0),
            id="nvidia-no-cache-report",
        ),
        pytest.param(
            {"prompt_tokens": 100, "completion_tokens": 1, "cache_read_input_tokens": 400},
            TokenUsage(100, 1, 100, 0),
            id="never-more-cached-than-prompted",
        ),
    ],
)
def test_usage_reads_every_providers_cache_report(
    usage: dict[str, object], expected: TokenUsage
) -> None:
    assert TokenUsage.of_mapping(usage) == expected


def test_usage_adds_up_cache_counts() -> None:
    total = TokenUsage(100, 10, 60, 20) + TokenUsage(200, 20, 150, 0)

    assert total == TokenUsage(300, 30, 210, 20)
    assert total.uncached_prompt_tokens == 70


def test_prices_parse_from_json_settings(settings: Settings, monkeypatch: object) -> None:
    parsed = Settings.model_validate(
        {
            **settings.model_dump(exclude_unset=True),
            "llm_prices": {"a/b": {"input_per_million": 1.5, "output_per_million": 3}},
        }
    )
    assert parsed.llm_prices["a/b"].output_per_million == 3


def test_only_owners_manage_the_workspace_and_admins_read_usage() -> None:
    assert has_permission(WorkspaceRole.OWNER, Permission.WORKSPACE_MANAGE)
    assert not has_permission(WorkspaceRole.ADMIN, Permission.WORKSPACE_MANAGE)
    assert has_permission(WorkspaceRole.ADMIN, Permission.USAGE_READ)
    assert not has_permission(WorkspaceRole.MEMBER, Permission.USAGE_READ)

"""Cost estimates from configured prices."""

from decimal import Decimal

from app.auth.permissions import Permission, has_permission
from app.core.config import ModelPrice, Settings
from app.db.models import WorkspaceRole
from app.services.usage import estimate_cost


def test_cost_uses_the_models_price(settings: Settings) -> None:
    priced = settings.model_copy(
        update={"llm_prices": {"m": ModelPrice(input_per_million=2, output_per_million=6)}}
    )

    assert estimate_cost(priced, "m", 1_000_000, 500_000) == Decimal("5.000000")
    assert estimate_cost(priced, "m", 1, 1) == Decimal("0.000008")


def test_unpriced_models_have_no_cost(settings: Settings) -> None:
    assert estimate_cost(settings, "unknown/model", 1_000, 1_000) is None
    assert estimate_cost(settings, None, 1_000, 1_000) is None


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

"""Settings parsing."""

import pytest

from app.core.config import Settings


@pytest.mark.parametrize("raw", ["", "   "])
def test_blank_nvidia_key_counts_as_not_configured(
    raw: str, monkeypatch: pytest.MonkeyPatch, settings: Settings
) -> None:
    # Regression: an empty key from .env.example looked configured, so every question
    # failed at the provider instead of returning a clear "not configured" error.
    monkeypatch.setenv("BELLA_NVIDIA_API_KEY", raw)

    loaded = Settings(
        _env_file=None,
        database_url=settings.database_url,
        redis_url=settings.redis_url,
        storage_access_key=settings.storage_access_key,
        storage_secret_key=settings.storage_secret_key,
    )

    assert loaded.nvidia_api_key is None

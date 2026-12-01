"""Engine construction must hand the configured URL to the driver unchanged."""

from pydantic import SecretStr

from app.core.config import Settings
from app.db.session import create_engine, create_migration_engine


def _settings_with_password(settings: Settings, encoded_password: str) -> Settings:
    url = f"postgresql+asyncpg://bella:{encoded_password}@localhost:5432/bella"
    return settings.model_copy(update={"database_url": SecretStr(url)})


def test_migration_engine_keeps_percent_encoded_password(settings: Settings) -> None:
    # Regression: env.py used to escape "%" as "%%" for configparser even though the URL
    # never went through configparser, so "p%40ss" reached the driver as "p%@ss".
    engine = create_migration_engine(_settings_with_password(settings, "p%40ss%25"))
    assert engine.url.password == "p@ss%"


def test_app_engine_keeps_percent_encoded_password(settings: Settings) -> None:
    engine = create_engine(_settings_with_password(settings, "p%40ss"))
    assert engine.url.password == "p@ss"

"""Create the development workspace. Idempotent. Run with: python -m app.seed"""

import asyncio

import structlog

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_migration_engine, create_session_factory
from app.repositories.workspaces import WorkspaceRepository

logger = structlog.get_logger(__name__)


async def seed(settings: Settings) -> None:
    if settings.is_production:
        raise SystemExit("Refusing to seed a development workspace in production.")
    engine = create_migration_engine(settings)
    try:
        async with create_session_factory(engine)() as session:
            created = await WorkspaceRepository(session).create_if_missing(
                settings.dev_workspace_id, settings.dev_workspace_name
            )
            await session.commit()
    finally:
        await engine.dispose()
    logger.info(
        "dev_workspace_seeded", workspace_id=str(settings.dev_workspace_id), created=created
    )


def main() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    asyncio.run(seed(settings))


if __name__ == "__main__":
    main()

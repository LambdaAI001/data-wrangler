"""Masking statistics for a workspace, from the ``privacy.masked`` audit events."""

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AuditEvent
from app.schemas.privacy import PrivacyStats


async def privacy_stats(session: AsyncSession, workspace_id: uuid.UUID, days: int) -> PrivacyStats:
    since = datetime.now(UTC) - timedelta(days=days)
    statement = select(AuditEvent.details).where(
        AuditEvent.workspace_id == workspace_id,
        AuditEvent.action == "privacy.masked",
        AuditEvent.created_at >= since,
    )
    by_type: Counter[str] = Counter()
    answers = 0
    for details in (await session.execute(statement)).scalars():
        answers += 1
        counts = details.get("counts") if isinstance(details, dict) else None
        for entity, count in (counts or {}).items():
            if isinstance(count, int):
                by_type[str(entity)] += count
    return PrivacyStats(
        days=days,
        answers_protected=answers,
        values_masked=sum(by_type.values()),
        by_type=dict(by_type.most_common()),
    )

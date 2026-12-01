"""Background jobs, stored in Postgres and claimed by workers."""

import enum
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, string_enum


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class Job(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A unit of background work.

    Enqueued in the same transaction as the row it concerns, so work is never lost or
    started for a change that rolled back. A running job holds a lease (``locked_at``,
    renewed by heartbeats); a job whose worker died is picked up again once it expires.
    """

    __tablename__ = "jobs"
    __table_args__ = (
        # Workers look for the oldest due job; a partial index keeps that scan small.
        Index(
            "ix_jobs_queued_run_after",
            "run_after",
            postgresql_where="status = 'queued'",
        ),
        Index("ix_jobs_running_locked_at", "locked_at", postgresql_where="status = 'running'"),
    )

    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    status: Mapped[JobStatus] = mapped_column(
        string_enum(JobStatus, "job_status"), nullable=False, default=JobStatus.QUEUED
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    run_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    locked_by: Mapped[str | None] = mapped_column(String(128))
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

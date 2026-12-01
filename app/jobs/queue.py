"""The job queue: a ``jobs`` table claimed with ``FOR UPDATE SKIP LOCKED``.

Many workers can poll at once; ``SKIP LOCKED`` hands each job to exactly one of them
without blocking the others.
"""

import uuid
from datetime import timedelta
from typing import Any, Protocol

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.telemetry import inject_trace
from app.db.models import Job, JobStatus


class JobScheduler(Protocol):
    def enqueue(self, kind: str, payload: dict[str, Any], *, max_attempts: int) -> None: ...


class SessionJobs:
    """Enqueues into a given session, i.e. into the caller's transaction."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def enqueue(self, kind: str, payload: dict[str, Any], *, max_attempts: int) -> None:
        enqueue(self._session, kind, payload, max_attempts=max_attempts)


def enqueue(
    session: AsyncSession, kind: str, payload: dict[str, Any], *, max_attempts: int = 3
) -> Job:
    """Add a job to ``session``; it becomes visible when the caller commits.

    The current trace travels in the payload, so the worker's span joins the request's.
    """
    payload = dict(payload)
    inject_trace(payload)
    job = Job(id=uuid.uuid4(), kind=kind, payload=payload, max_attempts=max_attempts)
    session.add(job)
    return job


class JobQueue:
    """Worker-side operations, each in its own short transaction."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def claim(self, worker_id: str, kinds: list[str]) -> Job | None:
        """Take the oldest due job of one of ``kinds``, or None if there is none."""
        due = (
            select(Job.id)
            .where(Job.status == JobStatus.QUEUED, Job.run_after <= func.now(), Job.kind.in_(kinds))
            .order_by(Job.run_after, Job.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        statement = (
            update(Job)
            .where(Job.id == due)
            .values(
                status=JobStatus.RUNNING,
                locked_by=worker_id,
                locked_at=func.now(),
                attempts=Job.attempts + 1,
            )
            .returning(Job)
        )
        async with self._session_factory() as session:
            job = (await session.execute(statement)).scalar_one_or_none()
            await session.commit()
        return job

    async def heartbeat(self, job_id: uuid.UUID, worker_id: str) -> bool:
        """Renew the lease. False means the job is no longer ours (it was reaped)."""
        async with self._session_factory() as session:
            result = await session.execute(
                update(Job)
                .where(self._owned(job_id, worker_id))
                .values(locked_at=func.now())
                .returning(Job.id)
            )
            await session.commit()
        return result.scalar_one_or_none() is not None

    async def complete(self, job_id: uuid.UUID, worker_id: str) -> None:
        await self._finish(job_id, worker_id, JobStatus.SUCCEEDED, None)

    async def fail(
        self, job_id: uuid.UUID, worker_id: str, error: str, *, retry: bool, backoff_s: float
    ) -> bool:
        """Record a failure; requeue after ``backoff_s`` if retries remain.

        Returns True if the job will be retried.
        """
        async with self._session_factory() as session:
            if retry:
                requeued = await session.execute(
                    update(Job)
                    .where(self._owned(job_id, worker_id), Job.attempts < Job.max_attempts)
                    .values(
                        status=JobStatus.QUEUED,
                        locked_by=None,
                        locked_at=None,
                        run_after=func.now() + timedelta(seconds=backoff_s),
                        last_error=error[:4000],
                    )
                    .returning(Job.id)
                )
                if requeued.scalar_one_or_none() is not None:
                    await session.commit()
                    return True
            await session.execute(
                update(Job)
                .where(self._owned(job_id, worker_id))
                .values(
                    status=JobStatus.FAILED,
                    locked_by=None,
                    locked_at=None,
                    finished_at=func.now(),
                    last_error=error[:4000],
                )
            )
            await session.commit()
        return False

    async def release(self, job_id: uuid.UUID, worker_id: str) -> None:
        """Hand a job back unfinished (worker shutting down); the attempt does not count."""
        async with self._session_factory() as session:
            await session.execute(
                update(Job)
                .where(self._owned(job_id, worker_id))
                .values(
                    status=JobStatus.QUEUED,
                    locked_by=None,
                    locked_at=None,
                    attempts=Job.attempts - 1,
                    run_after=func.now(),
                )
            )
            await session.commit()

    async def reap(self, lease_s: float) -> list[Job]:
        """Recover jobs whose worker stopped heartbeating (crashed or was killed).

        Jobs with attempts left are requeued. The others are marked failed and returned,
        so their handler can clean up (e.g. tell the user an answer was interrupted).
        """
        expired = and_(
            Job.status == JobStatus.RUNNING,
            Job.locked_at < func.now() - timedelta(seconds=lease_s),
        )
        async with self._session_factory() as session:
            await session.execute(
                update(Job)
                .where(expired, Job.attempts < Job.max_attempts)
                .values(
                    status=JobStatus.QUEUED, locked_by=None, locked_at=None, run_after=func.now()
                )
            )
            abandoned = (
                (
                    await session.execute(
                        update(Job)
                        .where(expired, Job.attempts >= Job.max_attempts)
                        .values(
                            status=JobStatus.FAILED,
                            locked_by=None,
                            locked_at=None,
                            finished_at=func.now(),
                            last_error="The worker running this job stopped responding.",
                        )
                        .returning(Job)
                    )
                )
                .scalars()
                .all()
            )
            await session.commit()
        return list(abandoned)

    async def _finish(
        self, job_id: uuid.UUID, worker_id: str, status: JobStatus, error: str | None
    ) -> None:
        async with self._session_factory() as session:
            await session.execute(
                update(Job)
                .where(self._owned(job_id, worker_id))
                .values(
                    status=status,
                    locked_by=None,
                    locked_at=None,
                    finished_at=func.now(),
                    last_error=error,
                )
            )
            await session.commit()

    @staticmethod
    def _owned(job_id: uuid.UUID, worker_id: str) -> Any:
        return and_(Job.id == job_id, Job.locked_by == worker_id, Job.status == JobStatus.RUNNING)

"""The Postgres job queue and worker loop, against a real database."""

import uuid
from collections.abc import AsyncIterator
from datetime import timedelta

import anyio
import pytest
from opentelemetry import trace
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.db.models import Job, JobStatus
from app.db.session import create_session_factory
from app.jobs.queue import JobQueue, enqueue
from app.jobs.worker import PermanentJobError, Worker, WorkerConfig
from tests import otel

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

FAST = WorkerConfig(concurrency=1, poll_interval_s=0.05, lease_s=30, retry_base_s=60)


@pytest.fixture
async def sessions(migrated_database: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(migrated_database, poolclass=NullPool)
    yield create_session_factory(engine)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE jobs"))
    await engine.dispose()


async def _enqueue(
    sessions: async_sessionmaker[AsyncSession], kind: str = "test", **payload: object
) -> uuid.UUID:
    async with sessions() as session:
        job = enqueue(session, kind, dict(payload), max_attempts=2)
        await session.commit()
    return job.id


async def _get(sessions: async_sessionmaker[AsyncSession], job_id: uuid.UUID) -> Job:
    async with sessions() as session:
        job = await session.get(Job, job_id)
    assert job is not None
    return job


async def test_enqueue_is_part_of_the_callers_transaction(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with sessions() as session:
        enqueue(session, "test", {})
        await session.rollback()  # the change it belonged to failed

    assert await JobQueue(sessions).claim("w1", ["test"]) is None


async def test_claim_takes_each_job_exactly_once(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    queued = {await _enqueue(sessions, n=n) for n in range(20)}
    queue = JobQueue(sessions)
    claimed: list[uuid.UUID] = []

    async def claimer(worker: str) -> None:
        while (job := await queue.claim(worker, ["test"])) is not None:
            claimed.append(job.id)

    async with anyio.create_task_group() as tasks:
        for n in range(5):
            tasks.start_soon(claimer, f"w{n}")

    assert sorted(claimed) == sorted(queued)  # all claimed, none twice


async def test_only_requested_kinds_are_claimed(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    await _enqueue(sessions, kind="other")
    assert await JobQueue(sessions).claim("w1", ["test"]) is None


async def test_failure_retries_with_backoff_then_fails(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _enqueue(sessions)
    queue = JobQueue(sessions)

    job = await queue.claim("w1", ["test"])
    assert job is not None
    assert await queue.fail(job_id, "w1", "boom", retry=True, backoff_s=60) is True
    assert await queue.claim("w1", ["test"]) is None  # not due for a minute

    async with sessions() as session:  # pretend the minute has passed
        await session.execute(update(Job).values(run_after=func.now()))
        await session.commit()
    assert await queue.claim("w1", ["test"]) is not None
    assert await queue.fail(job_id, "w1", "boom again", retry=True, backoff_s=60) is False

    final = await _get(sessions, job_id)
    assert final.status is JobStatus.FAILED
    assert final.attempts == 2
    assert final.last_error == "boom again"


async def test_reaper_recovers_jobs_from_dead_workers(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    retryable = await _enqueue(sessions)
    exhausted = await _enqueue(sessions)
    queue = JobQueue(sessions)
    for _ in range(2):
        await queue.claim("dead-worker", ["test"])
    async with sessions() as session:
        await session.execute(
            update(Job).where(Job.id == exhausted).values(attempts=Job.max_attempts)
        )
        await session.execute(update(Job).values(locked_at=func.now() - timedelta(minutes=10)))
        await session.commit()

    abandoned = await queue.reap(lease_s=60)

    assert [job.id for job in abandoned] == [exhausted]
    assert (await _get(sessions, retryable)).status is JobStatus.QUEUED
    assert (await _get(sessions, exhausted)).status is JobStatus.FAILED


async def test_heartbeat_renews_lease_only_for_the_owner(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _enqueue(sessions)
    queue = JobQueue(sessions)
    await queue.claim("w1", ["test"])

    assert await queue.heartbeat(job_id, "w1") is True
    assert await queue.heartbeat(job_id, "someone-else") is False


async def test_worker_runs_handlers_and_records_outcomes(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    ok, transient, permanent = [await _enqueue(sessions, mode=m) for m in ("ok", "t", "p")]
    seen: list[str] = []

    async def handler(job: Job) -> None:
        seen.append(job.payload["mode"])
        if job.payload["mode"] == "t":
            raise ConnectionError("storage blip")
        if job.payload["mode"] == "p":
            raise PermanentJobError("bad input")

    worker = Worker(JobQueue(sessions), {"test": handler}, FAST)
    while await worker.run_once():
        pass

    assert seen == ["ok", "t", "p"]
    assert (await _get(sessions, ok)).status is JobStatus.SUCCEEDED
    assert (await _get(sessions, transient)).status is JobStatus.QUEUED  # will retry
    failed = await _get(sessions, permanent)
    assert failed.status is JobStatus.FAILED
    assert failed.attempts == 1


async def test_shutdown_hands_unfinished_jobs_back(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _enqueue(sessions)
    started = anyio.Event()

    async def slow(_: Job) -> None:
        started.set()
        await anyio.sleep_forever()

    config = WorkerConfig(concurrency=1, poll_interval_s=0.05, lease_s=30, shutdown_grace_s=0.1)
    worker = Worker(JobQueue(sessions), {"test": slow}, config)
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(worker.run)
            await started.wait()
            worker.stop()

    job = await _get(sessions, job_id)
    assert job.status is JobStatus.QUEUED
    assert job.attempts == 0  # an interrupted attempt does not count


async def test_abandoned_handler_is_called(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    job_id = await _enqueue(sessions)
    queue = JobQueue(sessions)
    await queue.claim("dead", ["test"])
    async with sessions() as session:
        await session.execute(
            update(Job).values(attempts=Job.max_attempts, locked_at=func.now() - timedelta(hours=1))
        )
        await session.commit()
    abandoned: list[uuid.UUID] = []
    reported = anyio.Event()

    async def on_abandoned(job: Job) -> None:
        abandoned.append(job.id)
        reported.set()

    worker = Worker(
        queue,
        {"test": on_abandoned},
        WorkerConfig(concurrency=1, poll_interval_s=0.05, lease_s=1),
        abandoned_handlers={"test": on_abandoned},
    )
    with anyio.fail_after(10):
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(worker.run)
            await reported.wait()
            worker.stop()

    assert abandoned == [job_id]
    async with sessions() as session:
        status = (await session.execute(select(Job.status).where(Job.id == job_id))).scalar_one()
    assert status is JobStatus.FAILED


async def test_job_span_joins_the_enqueuing_requests_trace(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    otel.install()
    otel.SPANS.clear()
    succeeded_before = otel.metric_total("bella.jobs", kind="test", outcome="succeeded")
    with trace.get_tracer("test").start_as_current_span("POST /api/v1/datasets") as request:
        await _enqueue(sessions)

    async def handler(_: Job) -> None:
        return None

    worker = Worker(JobQueue(sessions), {"test": handler}, FAST)
    assert await worker.run_once()

    [job_span] = otel.spans("job test")
    assert job_span.context is not None
    assert job_span.context.trace_id == request.get_span_context().trace_id
    assert (job_span.attributes or {})["job.outcome"] == "succeeded"
    assert otel.metric_total("bella.jobs", kind="test", outcome="succeeded") == succeeded_before + 1

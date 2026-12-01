"""The worker loop: claim jobs, run their handlers, keep leases alive, recover the dead."""

import os
import socket
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

import anyio
import structlog
from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from app.core.metrics import JOB_DURATION, JOB_QUEUE_WAIT, JOBS
from app.core.telemetry import extract_trace
from app.db.models import Job
from app.jobs.queue import JobQueue

logger = structlog.get_logger(__name__)
_tracer = trace.get_tracer(__name__)


class PermanentJobError(Exception):
    """A failure that retrying cannot fix (bad input). The job fails at once."""


JobHandler = Callable[[Job], Awaitable[None]]
AbandonedHandler = Callable[[Job], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class WorkerConfig:
    concurrency: int = 4
    poll_interval_s: float = 1.0
    lease_s: float = 60.0
    retry_base_s: float = 5.0
    shutdown_grace_s: float = 60.0


@dataclass
class Worker:
    """Runs ``handlers`` (by job kind) until ``stop()`` is called.

    Each slot handles one job at a time. While a job runs its lease is renewed every
    third of ``lease_s``; if the process dies, another worker's reaper requeues the job
    (or, when out of attempts, passes it to the kind's abandoned handler).
    """

    queue: JobQueue
    handlers: dict[str, JobHandler]
    config: WorkerConfig = field(default_factory=WorkerConfig)
    abandoned_handlers: dict[str, AbandonedHandler] = field(default_factory=dict)
    worker_id: str = field(
        default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    )

    def __post_init__(self) -> None:
        self._stopping = anyio.Event()

    def stop(self) -> None:
        self._stopping.set()

    async def run(self) -> None:
        logger.info(
            "worker_started",
            worker_id=self.worker_id,
            kinds=sorted(self.handlers),
            concurrency=self.config.concurrency,
        )
        async with anyio.create_task_group() as tasks:
            for slot in range(self.config.concurrency):
                tasks.start_soon(self._slot, slot)
            tasks.start_soon(self._reaper)
        logger.info("worker_stopped", worker_id=self.worker_id)

    async def run_once(self) -> bool:
        """Claim and run a single job if one is due. Returns whether one ran (for tests)."""
        job = await self.queue.claim(self.worker_id, sorted(self.handlers))
        if job is None:
            return False
        await self._execute(job)
        return True

    async def _slot(self, slot: int) -> None:
        while not self._stopping.is_set():
            try:
                ran = await self.run_once()
            except Exception:
                logger.exception("worker_claim_failed", slot=slot)
                ran = False
            if not ran:
                with anyio.move_on_after(self.config.poll_interval_s):
                    await self._stopping.wait()

    async def _execute(self, job: Job) -> None:
        waited = (datetime.now(UTC) - job.run_after).total_seconds()
        JOB_QUEUE_WAIT.record(max(waited, 0.0), {"kind": job.kind})
        with _tracer.start_as_current_span(
            f"job {job.kind}",
            context=extract_trace(job.payload),
            kind=SpanKind.CONSUMER,
            attributes={"job.id": str(job.id), "job.kind": job.kind, "job.attempt": job.attempts},
        ) as span:
            started = time.perf_counter()
            result = await self._execute_in_span(job)
            span.set_attribute("job.outcome", result)
            if result in ("failed", "retrying"):
                span.set_status(Status(StatusCode.ERROR))
            JOBS.add(1, {"kind": job.kind, "outcome": result})
            JOB_DURATION.record(time.perf_counter() - started, {"kind": job.kind})

    async def _execute_in_span(self, job: Job) -> str:
        """Run the job; returns its outcome: succeeded, retrying, failed, released or lost."""
        log = logger.bind(job_id=str(job.id), kind=job.kind, attempt=job.attempts)
        handler = self.handlers[job.kind]
        outcome: BaseException | None = None
        ended_by: str | None = None  # "shutdown" or "lease_lost" when the job was cut short

        async with anyio.create_task_group() as tasks:

            async def work() -> None:
                nonlocal outcome
                try:
                    await handler(job)
                except Exception as exc:  # noqa: BLE001  (every failure is recorded below)
                    outcome = exc
                finally:
                    tasks.cancel_scope.cancel()  # stop the helpers below

            async def heartbeat() -> None:
                nonlocal ended_by
                while True:
                    await anyio.sleep(self.config.lease_s / 3)
                    if not await self.queue.heartbeat(job.id, self.worker_id):
                        # We stalled past the lease and the job was given to someone else.
                        ended_by = "lease_lost"
                        tasks.cancel_scope.cancel()
                        return

            async def watch_shutdown() -> None:
                nonlocal ended_by
                await self._stopping.wait()
                await anyio.sleep(self.config.shutdown_grace_s)
                ended_by = "shutdown"
                tasks.cancel_scope.cancel()

            tasks.start_soon(work)
            tasks.start_soon(heartbeat)
            tasks.start_soon(watch_shutdown)

        result = "lost"
        with anyio.CancelScope(shield=True):
            if ended_by == "lease_lost":
                log.error("job_lease_lost")
            elif ended_by == "shutdown":
                log.warning("job_released_on_shutdown")
                await self.queue.release(job.id, self.worker_id)
                result = "released"
            elif outcome is None:
                await self.queue.complete(job.id, self.worker_id)
                log.info("job_succeeded")
                result = "succeeded"
            else:
                permanent = isinstance(outcome, PermanentJobError)
                backoff = self.config.retry_base_s * 2 ** max(job.attempts - 1, 0)
                retrying = await self.queue.fail(
                    job.id,
                    self.worker_id,
                    f"{type(outcome).__name__}: {outcome}",
                    retry=not permanent,
                    backoff_s=backoff,
                )
                log.warning(
                    "job_failed",
                    error_type=type(outcome).__name__,
                    retrying=retrying,
                    exc_info=None if permanent else outcome,
                )
                result = "retrying" if retrying else "failed"
        return result

    async def _reaper(self) -> None:
        while not self._stopping.is_set():
            try:
                for job in await self.queue.reap(self.config.lease_s):
                    logger.error("job_abandoned", job_id=str(job.id), kind=job.kind)
                    JOBS.add(1, {"kind": job.kind, "outcome": "abandoned"})
                    on_abandoned = self.abandoned_handlers.get(job.kind)
                    if on_abandoned is not None:
                        await on_abandoned(job)
            except Exception:
                logger.exception("worker_reap_failed")
            with anyio.move_on_after(self.config.lease_s / 2):
                await self._stopping.wait()

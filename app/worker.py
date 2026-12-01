"""The background worker process. Run with: python -m app.worker

Runs the same code as the API but serves jobs instead of requests. Scale by running more
worker processes; the queue hands each job to exactly one of them.
"""

import signal
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import anyio
import structlog

from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.db.session import create_engine, create_session_factory
from app.infra.storage import create_object_storage
from app.jobs.queue import JobQueue
from app.jobs.worker import Worker, WorkerConfig
from app.services.dataset_processing import DATASET_JOB, DatasetProcessor

logger = structlog.get_logger(__name__)


@asynccontextmanager
async def build_worker(settings: Settings) -> AsyncIterator[Worker]:
    """The worker with every job handler wired to real resources."""
    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)
        session_factory = create_session_factory(engine)
        storage = await stack.enter_async_context(create_object_storage(settings))

        datasets = DatasetProcessor(session_factory, storage, settings)
        yield Worker(
            JobQueue(session_factory),
            handlers={DATASET_JOB: datasets.handle},
            abandoned_handlers={DATASET_JOB: datasets.abandoned},
            config=WorkerConfig(
                concurrency=settings.worker_concurrency,
                poll_interval_s=settings.worker_poll_interval_s,
                lease_s=settings.job_lease_s,
                retry_base_s=settings.job_retry_base_s,
                shutdown_grace_s=settings.shutdown_grace_s,
            ),
        )


async def _stop_on_signal(worker: Worker) -> None:
    signals = [signal.SIGINT] if sys.platform == "win32" else [signal.SIGTERM, signal.SIGINT]
    with anyio.open_signal_receiver(*signals) as received:
        async for signum in received:
            logger.info("worker_stopping", signal=signal.Signals(signum).name)
            worker.stop()
            return


async def main() -> None:
    settings = get_settings()
    configure_logging(level=settings.log_level, json_logs=settings.log_json)
    async with build_worker(settings) as worker, anyio.create_task_group() as tasks:
        tasks.start_soon(_stop_on_signal, worker)
        await worker.run()
        tasks.cancel_scope.cancel()


if __name__ == "__main__":
    anyio.run(main)

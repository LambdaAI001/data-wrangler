"""The background worker process. Run with: python -m app.worker

Runs the same code as the API but serves jobs instead of requests. Scale by running more
worker processes; the queue hands each job to exactly one of them.
"""

import signal
import sys
import tempfile
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import anyio
import httpx
import structlog
from haystack.components.generators.chat.types import ChatGenerator

from app.agent.follow_ups import FollowUpSuggester
from app.agent.llm import (
    build_chat_generator,
    build_deep_generator,
    build_follow_ups_generator,
    build_review_generator,
)
from app.agent.service import AgentService
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging
from app.core.telemetry import setup_telemetry
from app.db.session import create_engine, create_session_factory
from app.executor import CodeExecutor
from app.executor.sandbox import SandboxExecutor
from app.executor.subprocess import ExecutorLimits, SubprocessExecutor
from app.infra.cache import create_redis
from app.infra.parquet_cache import ParquetCache
from app.infra.storage import create_object_storage
from app.infra.turn_events import TurnEvents
from app.jobs.queue import JobQueue
from app.jobs.worker import Worker, WorkerConfig
from app.privacy.detector import PiiDetector, detector_for
from app.services.artifacts import ArtifactService
from app.services.connections import IMPORT_JOB
from app.services.conversations import TURN_JOB
from app.services.dataset_import import DatasetImporter
from app.services.dataset_processing import DATASET_JOB, DatasetProcessor
from app.services.saved_tables import SavedTableStore
from app.services.turns import TurnRunner

logger = structlog.get_logger(__name__)


async def load_detector(settings: Settings) -> PiiDetector | None:
    """Load Presidio once per worker. On failure answers fail closed (nothing is sent to
    the model unmasked) rather than the worker refusing to start, so datasets still process."""
    if not settings.privacy_enabled:
        logger.warning("privacy_disabled")
        return None
    models = {"model": settings.privacy_spacy_model, "name_model": settings.privacy_name_model}
    try:
        detector = await anyio.to_thread.run_sync(detector_for, settings)
    except Exception:
        logger.exception("privacy_detector_failed", **models)
        return None
    logger.info("privacy_detector_ready", **models)
    return detector


def _deep_generator(settings: Settings, stack: AsyncExitStack) -> ChatGenerator | None:
    """Deep analysis's own model when one is configured; None uses the main generator."""
    deep = build_deep_generator(settings)
    if deep is not None:
        stack.push_async_callback(deep.close_async)  # type: ignore[attr-defined]
    return deep


def _review_generator(settings: Settings, stack: AsyncExitStack) -> ChatGenerator | None:
    """Deep analysis's own reviewer when one is configured; None reviews with the deep model."""
    reviewer = build_review_generator(settings)
    if reviewer is not None:
        stack.push_async_callback(reviewer.close_async)  # type: ignore[attr-defined]
    return reviewer


def _follow_up_suggester(
    main: ChatGenerator | None, settings: Settings, stack: AsyncExitStack
) -> FollowUpSuggester | None:
    """The follow-ups job's own model when one is configured, else the main generator."""
    if main is None:
        return None
    own = build_follow_ups_generator(settings)
    if own is None:
        return FollowUpSuggester(main)
    stack.push_async_callback(own.close_async)  # type: ignore[attr-defined]
    return FollowUpSuggester(own)


@asynccontextmanager
async def build_worker(settings: Settings) -> AsyncIterator[Worker]:
    """The worker with every job handler wired to real resources."""
    async with AsyncExitStack() as stack:
        engine = create_engine(settings)
        stack.push_async_callback(engine.dispose)
        stack.callback(setup_telemetry(settings, "bella-worker", engine).shutdown)
        session_factory = create_session_factory(engine)
        storage = await stack.enter_async_context(create_object_storage(settings))
        redis = create_redis(settings)
        stack.push_async_callback(redis.aclose)
        http = await stack.enter_async_context(httpx.AsyncClient(timeout=30))
        generator = build_chat_generator(settings)
        if generator is None:
            logger.warning(
                "llm_not_configured",
                provider=settings.llm_provider.value,
                missing=settings.missing_credentials(settings.llm_provider),
            )
        else:
            stack.push_async_callback(generator.close_async)  # type: ignore[attr-defined]

        detector = await load_detector(settings)
        datasets = DatasetProcessor(session_factory, storage, settings, detector)
        imports = DatasetImporter(session_factory, storage, settings, detector)
        turns = TurnRunner(
            session_factory,
            AgentService(
                settings,
                generator,
                build_executor(settings, http),
                storage,
                ParquetCache(
                    storage,
                    Path(settings.worker_cache_dir or Path(tempfile.gettempdir()) / "bella-cache"),
                    settings.worker_cache_max_bytes,
                ),
                detector,
                _deep_generator(settings, stack),
                _review_generator(settings, stack),
            ),
            ArtifactService(session_factory, storage),
            TurnEvents(redis, retention_s=settings.turn_events_retention_s),
            settings,
            _follow_up_suggester(generator, settings, stack),
            tables=SavedTableStore(session_factory, storage, settings, detector),
        )
        yield Worker(
            JobQueue(session_factory),
            handlers={
                DATASET_JOB: datasets.handle,
                IMPORT_JOB: imports.handle,
                TURN_JOB: turns.handle,
            },
            abandoned_handlers={
                DATASET_JOB: datasets.abandoned,
                IMPORT_JOB: imports.abandoned,
                TURN_JOB: turns.abandoned,
            },
            config=WorkerConfig(
                concurrency=settings.worker_concurrency,
                poll_interval_s=settings.worker_poll_interval_s,
                lease_s=settings.job_lease_s,
                retry_base_s=settings.job_retry_base_s,
                shutdown_grace_s=settings.worker_shutdown_grace_s,
            ),
        )


def build_executor(settings: Settings, http: httpx.AsyncClient) -> CodeExecutor:
    if settings.executor_backend == "sandbox" and settings.sandbox_token is not None:
        return SandboxExecutor(
            http,
            settings.sandbox_url,
            settings.sandbox_token.get_secret_value(),
            max_artifacts=settings.executor_max_artifacts,
            max_artifact_bytes=settings.executor_max_artifact_bytes,
            max_tables=settings.executor_max_tables,
            max_table_bytes=settings.executor_max_table_bytes,
            slots=settings.sandbox_slots,
            session_wait_s=settings.sandbox_session_wait_s,
        )
    logger.warning("code_runs_without_sandbox", hint="development only")
    return SubprocessExecutor(ExecutorLimits.from_settings(settings))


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

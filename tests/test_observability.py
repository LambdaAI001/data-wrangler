"""Traces, metrics and log correlation, recorded in memory."""

import uuid
from typing import cast

import pytest
from haystack.components.generators.chat.types import ChatGenerator
from opentelemetry import trace
from sqlalchemy.ext.asyncio import create_async_engine

from app.agent.events import AgentEvent
from app.agent.service import AgentService
from app.core.config import Settings
from app.core.telemetry import add_trace_ids, extract_trace, inject_trace, setup_telemetry
from app.db.models import Artifact, Dataset, DatasetStatus
from app.executor import ArtifactFile, ExecutionResult
from tests import otel
from tests.fakes import FakeExecutor, FakeStorage, ScriptedChatGenerator, answer, tool_call

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def telemetry() -> None:
    otel.install()
    otel.SPANS.clear()


def test_trace_context_survives_a_trip_through_a_job_payload() -> None:
    tracer = trace.get_tracer("test")
    payload: dict[str, object] = {"dataset_id": "x"}
    with tracer.start_as_current_span("POST /api/v1/datasets") as request_span:
        inject_trace(payload)

    with tracer.start_as_current_span("job dataset.process", context=extract_trace(payload)) as job:
        pass

    assert job.get_span_context().trace_id == request_span.get_span_context().trace_id
    assert payload["dataset_id"] == "x"


def test_logs_carry_the_active_trace_ids() -> None:
    with trace.get_tracer("test").start_as_current_span("work") as span:
        event = add_trace_ids(None, "info", {"event": "something"})

    assert event["trace_id"] == format(span.get_span_context().trace_id, "032x")
    assert "span_id" in event
    assert "trace_id" not in add_trace_ids(None, "info", {"event": "outside"})


async def test_tool_calls_are_traced_and_counted(settings: Settings) -> None:
    before_ok = otel.metric_total("bella.tool.calls", tool="run_python", outcome="ok")
    before_error = otel.metric_total("bella.tool.calls", tool="run_python", outcome="error")
    generator = ScriptedChatGenerator(
        [
            tool_call("run_python", code="1/0"),
            tool_call("run_python", code="print(df_sales)"),
            answer("done"),
        ]
    )
    storage = FakeStorage()
    storage.objects["p"] = b"PAR1"
    dataset = Dataset(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        name="Sales",
        original_filename="s.csv",
        content_type="text/csv",
        size_bytes=1,
        upload_group_id=uuid.uuid4(),
        original_storage_key="o",
        parquet_storage_key="p",
        status=DatasetStatus.READY,
    )
    executor = FakeExecutor(
        ExecutionResult(stdout="", error="ZeroDivisionError"), ExecutionResult(stdout="ok")
    )

    async def record(file: ArtifactFile) -> Artifact:
        raise AssertionError

    async def emit(_: AgentEvent) -> None:
        return None

    await AgentService(settings, cast(ChatGenerator, generator), executor, storage).answer(
        "q", history=[], datasets=[dataset], record_artifact=record, emit=emit
    )

    tool_spans = otel.spans("tool run_python")
    assert [(s.attributes or {})["bella.tool.error"] for s in tool_spans] == [True, False]
    # The code is never recorded on spans (it can contain values from the data).
    assert all("print(df_sales)" not in str(s.attributes) for s in otel.spans())
    assert otel.metric_total("bella.tool.calls", tool="run_python", outcome="ok") == before_ok + 1
    assert (
        otel.metric_total("bella.tool.calls", tool="run_python", outcome="error")
        == before_error + 1
    )


def test_telemetry_is_off_unless_enabled(settings: Settings) -> None:
    engine = create_async_engine("postgresql+asyncpg://u:p@localhost/db")
    handles = setup_telemetry(settings, "bella-test", engine)

    assert handles.tracer_provider is None
    assert handles.meter_provider is None

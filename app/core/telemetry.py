"""OpenTelemetry: traces and metrics exported over OTLP, plus log correlation.

Off unless ``BELLA_OTEL_ENABLED`` is set; the OpenTelemetry API then stays a no-op, so
instrumented code costs next to nothing. Prompt and answer content is never put on
spans (Haystack content tracing stays off): traces carry ids, sizes, timings and tokens.
"""

from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass, field
from typing import Any

import structlog
from opentelemetry import context as otel_context
from opentelemetry import metrics, propagate, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.redis import RedisInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from sqlalchemy.ext.asyncio import AsyncEngine

from app import __version__
from app.core.config import Settings

logger = structlog.get_logger(__name__)

TRACE_KEY = "_trace"
"""Job payload key carrying the enqueuing request's trace context."""


@dataclass
class Telemetry:
    """Handles to flush and shut down on exit (empty when telemetry is off)."""

    tracer_provider: TracerProvider | None = None
    meter_provider: MeterProvider | None = None
    instrumented: list[Any] = field(default_factory=list)

    def shutdown(self) -> None:
        for instrumentor in self.instrumented:
            instrumentor.uninstrument()
        if self.tracer_provider is not None:
            self.tracer_provider.shutdown()
        if self.meter_provider is not None:
            self.meter_provider.shutdown()


def setup_telemetry(settings: Settings, service_name: str, engine: AsyncEngine) -> Telemetry:
    """Install exporters and library instrumentation for this process."""
    if not settings.otel_enabled:
        return Telemetry()
    resource = Resource.create(
        {
            "service.name": service_name,
            "service.version": __version__,
            "deployment.environment": settings.environment.value,
        }
    )
    endpoint = settings.otel_endpoint.rstrip("/")
    tracer_provider = TracerProvider(resource=resource)
    tracer_provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces"))
    )
    meter_provider = MeterProvider(
        resource=resource,
        metric_readers=[
            PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics"),
                export_interval_millis=int(settings.otel_metrics_interval_s * 1000),
            )
        ],
    )
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(meter_provider)

    telemetry = Telemetry(tracer_provider, meter_provider)
    sqlalchemy, redis, httpx = (
        SQLAlchemyInstrumentor(),
        RedisInstrumentor(),
        HTTPXClientInstrumentor(),
    )
    # The instrumentation declares support only below SQLAlchemy 2.1 and otherwise skips
    # itself (logging an error). It relies on SQLAlchemy's stable event API and was
    # verified on 2.1: spans for connects and statements, with parameters as placeholders
    # ($1), so no values reach the trace. Revisit when it officially supports 2.1.
    sqlalchemy.instrument(engine=engine.sync_engine, skip_dep_check=True)
    redis.instrument()
    httpx.instrument()  # covers calls to the LLM provider, the sandbox and Keycloak
    telemetry.instrumented += [sqlalchemy, redis, httpx]
    _enable_haystack_tracing()
    logger.info("telemetry_enabled", service=service_name, endpoint=endpoint)
    return telemetry


def _enable_haystack_tracing() -> None:
    # Imported here: only needed when telemetry is on.
    from haystack.tracing.tracer import enable_tracing
    from haystack_integrations.tracing.opentelemetry import OpenTelemetryTracer

    enable_tracing(OpenTelemetryTracer(trace.get_tracer("haystack")))


def inject_trace(payload: MutableMapping[str, Any]) -> None:
    """Carry the current trace into a job payload (W3C trace context)."""
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    if carrier:
        payload[TRACE_KEY] = carrier


def extract_trace(payload: Mapping[str, Any]) -> otel_context.Context:
    return propagate.extract(payload.get(TRACE_KEY) or {})


def add_trace_ids(_: Any, __: str, event: MutableMapping[str, Any]) -> MutableMapping[str, Any]:
    """structlog processor: put the active trace and span ids on every log line."""
    span = trace.get_current_span().get_span_context()
    if span.is_valid:
        event["trace_id"] = format(span.trace_id, "032x")
        event["span_id"] = format(span.span_id, "016x")
    return event

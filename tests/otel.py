"""In-memory OpenTelemetry providers for tests.

Global providers can be set only once per process, so they are installed on first use
and shared; tests clear the span exporter and compare metric values before and after.
"""

from typing import Any

from opentelemetry import metrics, trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

SPANS = InMemorySpanExporter()
METRICS = InMemoryMetricReader()
_installed = False


def install() -> None:
    global _installed
    if _installed:
        return
    tracer_provider = TracerProvider()
    tracer_provider.add_span_processor(SimpleSpanProcessor(SPANS))
    trace.set_tracer_provider(tracer_provider)
    metrics.set_meter_provider(MeterProvider(metric_readers=[METRICS]))
    _installed = True


def spans(name_prefix: str = "") -> list[ReadableSpan]:
    return [s for s in SPANS.get_finished_spans() if s.name.startswith(name_prefix)]


def metric_total(name: str, **attributes: Any) -> float:
    """Sum of a counter's (or histogram's count of) points matching ``attributes``."""
    data = METRICS.get_metrics_data()
    total = 0.0
    for resource in data.resource_metrics if data else []:
        for scope in resource.scope_metrics:
            for metric in scope.metrics:
                if metric.name != name:
                    continue
                for point in metric.data.data_points:
                    labels = point.attributes or {}
                    if all(labels.get(k) == v for k, v in attributes.items()):
                        # Counters have a value; histograms a count of recordings.
                        value: Any = getattr(point, "value", None)
                        total += float(value if value is not None else getattr(point, "count", 0))
    return total

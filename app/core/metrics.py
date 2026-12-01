"""Bella's metrics. Created from the global meter, which is a no-op until telemetry is on.

Attribute values are bounded (models, tool names, job kinds, outcomes), never ids, so
the number of time series stays small.
"""

from opentelemetry import metrics

_meter = metrics.get_meter("bella")

TURNS = _meter.create_counter(
    "bella.turns", unit="{turn}", description="Answered or failed turns, by outcome and model."
)
TURN_DURATION = _meter.create_histogram(
    "bella.turn.duration", unit="s", description="Time from turn start to answer."
)
LLM_TOKENS = _meter.create_counter(
    "bella.llm.tokens", unit="{token}", description="LLM tokens, by model and type."
)
LLM_COST = _meter.create_counter(
    "bella.llm.cost", unit="USD", description="Estimated LLM cost of priced models."
)
TOOL_CALLS = _meter.create_counter(
    "bella.tool.calls", unit="{call}", description="Agent tool calls, by tool and outcome."
)
TOOL_DURATION = _meter.create_histogram(
    "bella.tool.duration", unit="s", description="Agent tool call duration."
)
JOBS = _meter.create_counter(
    "bella.jobs", unit="{job}", description="Finished job attempts, by kind and outcome."
)
JOB_DURATION = _meter.create_histogram(
    "bella.job.duration", unit="s", description="Time a job attempt ran."
)
JOB_QUEUE_WAIT = _meter.create_histogram(
    "bella.job.queue_wait", unit="s", description="Time from enqueue to a worker claiming it."
)
DATASETS = _meter.create_counter(
    "bella.datasets.processed", unit="{dataset}", description="Processed uploads by outcome."
)
REFUSALS = _meter.create_counter(
    "bella.refusals",
    unit="{request}",
    description="Requests refused by rate limits or budgets, by reason.",
)

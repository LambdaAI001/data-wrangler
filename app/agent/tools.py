"""The agent's tools: list_datasets, describe_dataset and run_python.

Each invocation emits a call event and a result event, and is recorded in ``trace`` so the
assistant message can store exactly what ran. Tool failures are returned to the model as
text (so it can fix its code); they never abort the run.
"""

import json
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import structlog
from haystack.tools.tool import Tool
from opentelemetry import trace

from app.agent.datasets import AgentDataset, DatasetFiles
from app.agent.events import ArtifactEvent, EmitEvent, ToolCallEvent, ToolResultEvent
from app.core.config import Settings
from app.core.metrics import TOOL_CALLS, TOOL_DURATION
from app.db.models import Artifact
from app.executor import ArtifactFile, CodeExecutor

logger = structlog.get_logger(__name__)
_tracer = trace.get_tracer(__name__)

RecordArtifact = Callable[[ArtifactFile], Awaitable[Artifact]]

# What is kept on the message for later display; the model sees up to its own limit.
_TRACE_RESULT_CHARS = 4_000


class ToolError(Exception):
    """A problem the model caused and can fix (unknown dataset name, failing code)."""


class AgentToolbox:
    def __init__(
        self,
        datasets: Sequence[AgentDataset],
        files: DatasetFiles,
        executor: CodeExecutor,
        record_artifact: RecordArtifact,
        emit: EmitEvent,
        settings: Settings,
    ) -> None:
        self._datasets = list(datasets)
        self._files = files
        self._executor = executor
        self._record_artifact = record_artifact
        self._emit = emit
        self._settings = settings
        self.trace: list[dict[str, Any]] = []
        self.artifact_ids: list[uuid.UUID] = []
        self.successful_code_runs = 0
        self.outputs: dict[str, str] = {}
        """Each call's output as the model saw it, by call id (the trace keeps less)."""

    def tools(self) -> list[Tool]:
        return [
            Tool(
                name="list_datasets",
                description=(
                    "List the datasets available in this conversation, with the DataFrame "
                    "variable name each one is loaded into, and its size."
                ),
                parameters={"type": "object", "properties": {}},
                async_function=self.list_datasets,
            ),
            Tool(
                name="describe_dataset",
                description=(
                    "Describe one dataset: column descriptions written by its owners (when "
                    "set), column names and dtypes, null and unique counts, non-numeric codes "
                    "in numeric-looking text columns, sample rows and a numeric summary."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "dataset": {
                            "type": "string",
                            "description": "The variable name (e.g. df_sales) or dataset name.",
                        }
                    },
                    "required": ["dataset"],
                },
                async_function=self.describe_dataset,
            ),
            Tool(
                name="run_python",
                description=(
                    "Run Python code. Datasets are preloaded as DataFrames under their "
                    "variable names (except large ones); sql(query) runs DuckDB SQL over all "
                    "datasets as tables named by those variables and returns a DataFrame. "
                    "pd, np and plt are imported. Returns printed output (and the value of a "
                    "trailing expression), errors, and created charts."
                ),
                parameters={
                    "type": "object",
                    "properties": {"code": {"type": "string", "description": "Python code."}},
                    "required": ["code"],
                },
                async_function=self.run_python,
            ),
        ]

    async def list_datasets(self) -> str:
        return await self._invoke("list_datasets", {}, self._list_datasets)

    async def describe_dataset(self, dataset: str) -> str:
        return await self._invoke(
            "describe_dataset", {"dataset": dataset}, lambda _: self._describe(dataset)
        )

    async def run_python(self, code: str) -> str:
        return await self._invoke(
            "run_python", {"code": code}, lambda call_id: self._run(code, call_id)
        )

    async def _invoke(
        self,
        tool: str,
        arguments: dict[str, Any],
        body: Callable[[str], Awaitable[str]],
    ) -> str:
        call_id = uuid.uuid4().hex
        await self._emit(ToolCallEvent(call_id=call_id, tool=tool, arguments=arguments))
        started = time.perf_counter()
        is_error = False
        # The code itself is not put on the span: it can embed values from the data.
        with _tracer.start_as_current_span(f"tool {tool}", attributes={"bella.tool": tool}) as span:
            try:
                output = await body(call_id)
            except ToolError as exc:
                output, is_error = f"Error: {exc}", True
            except Exception:
                logger.exception("agent_tool_failed", tool=tool)
                output = "Error: the tool failed unexpectedly. Try a different approach."
                is_error = True
            span.set_attribute("bella.tool.error", is_error)
        duration_ms = int((time.perf_counter() - started) * 1000)
        TOOL_CALLS.add(1, {"tool": tool, "outcome": "error" if is_error else "ok"})
        TOOL_DURATION.record(duration_ms / 1000, {"tool": tool})

        output = _truncate(output, self._settings.agent_tool_result_max_chars)
        self.outputs[call_id] = output
        self.trace.append(
            {
                "call_id": call_id,
                "tool": tool,
                "arguments": arguments,
                "output": _truncate(output, _TRACE_RESULT_CHARS),
                "is_error": is_error,
                "duration_ms": duration_ms,
            }
        )
        await self._emit(
            ToolResultEvent(
                call_id=call_id,
                tool=tool,
                output=_truncate(output, _TRACE_RESULT_CHARS),
                is_error=is_error,
                duration_ms=duration_ms,
            )
        )
        return output

    async def _list_datasets(self, _: str) -> str:
        if not self._datasets:
            return "No datasets are available. Ask the user to upload one."
        return json.dumps(
            [
                {
                    "variable": d.variable,
                    "name": d.name,
                    "sheet": d.sheet_name,
                    "rows": d.row_count,
                    "columns": d.column_count,
                    "access": "sql() only (too large for a DataFrame)"
                    if d.large
                    else "DataFrame variable, or sql()",
                }
                for d in self._datasets
            ],
            ensure_ascii=False,
        )

    async def _describe(self, reference: str) -> str:
        wanted = reference.strip()
        for dataset in self._datasets:
            if wanted in (dataset.variable, dataset.name):
                notes = (
                    {"column_descriptions": dataset.column_notes} if dataset.column_notes else {}
                )
                return json.dumps(
                    {
                        "variable": dataset.variable,
                        "name": dataset.name,
                        **notes,
                        **dataset.profile,
                    },
                    ensure_ascii=False,
                    default=str,
                )
        names = ", ".join(d.variable for d in self._datasets) or "none"
        raise ToolError(f"Unknown dataset '{reference}'. Available variables: {names}.")

    async def _run(self, code: str, call_id: str) -> str:
        paths = await self._files.for_code(code, self._datasets)
        result = await self._executor.execute(code, paths, self._settings.executor_timeout_s)

        created = []
        for file in result.artifacts:
            artifact = await self._record_artifact(file)
            self.artifact_ids.append(artifact.id)
            created.append(file.filename)
            await self._emit(
                ArtifactEvent(
                    call_id=call_id,
                    artifact_id=artifact.id,
                    filename=artifact.filename,
                    content_type=artifact.content_type,
                )
            )

        sections = []
        if result.stdout:
            suffix = "\n[output truncated]" if result.output_truncated else ""
            sections.append(f"Output:\n{result.stdout.rstrip()}{suffix}")
        if created:
            sections.append("Charts created and shown to the user: " + ", ".join(created))
        if result.error:
            sections.append(f"Error:\n{result.error}")
            raise ToolError("\n\n".join(sections))
        self.successful_code_runs += 1
        return "\n\n".join(sections) or "The code ran successfully and printed nothing."


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = f"\n[... truncated {len(text) - limit} characters]"
    return text[: max(limit - len(marker), 0)] + marker

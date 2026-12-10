"""The agent's tools: list_datasets, describe_dataset, run_python and ask_user.

Code can keep a table for later questions with ``save_table`` (see
app.services.saved_tables); the run's output says what was kept.

Each data tool invocation emits a call event and a result event, and is recorded in
``trace`` so the assistant message can store exactly what ran. Tool failures are returned
to the model as text (so it can fix its code); they never abort the run.

``ask_user`` is different: it ends the turn with a clarifying question (the answer) and
options the user can pick, so it is neither shown as a step nor traced.
"""

import dataclasses
import json
import time
import uuid
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import structlog
from haystack.tools.tool import Tool
from opentelemetry import trace

from app.agent.datasets import AgentDataset, DatasetFiles, TableNotSavedError, variable_for
from app.agent.events import (
    ArtifactEvent,
    EmitEvent,
    TableSavedEvent,
    ToolCallEvent,
    ToolResultEvent,
)
from app.core.config import Settings
from app.core.metrics import TOOL_CALLS, TOOL_DURATION
from app.db.models import Artifact, SavedTable
from app.executor import (
    ArtifactFile,
    ExecutionResult,
    ExecutionSession,
    SmallGroupRule,
    TableFile,
)
from app.privacy.known_values import pii_columns

logger = structlog.get_logger(__name__)
_tracer = trace.get_tracer(__name__)

RecordArtifact = Callable[[ArtifactFile], Awaitable[Artifact]]
SaveTable = Callable[[TableFile, frozenset[uuid.UUID]], Awaitable[SavedTable]]
"""Keeps a table for the conversation, given the datasets it was computed from; raises
TableNotSavedError when it is refused."""

ASK_USER = "ask_user"
MAX_OPTIONS = 5
_QUESTION_CHARS = 500
_OPTION_CHARS = 120

# What is kept on the message for later display; the model sees up to its own limit.
_TRACE_RESULT_CHARS = 4_000

_NOT_REBUILT = (
    "Note: this answer was interrupted and resumed, and its Python session could not be "
    "fully rebuilt: some variables from earlier runs may be missing. Define again what you "
    "still need."
)
_HIDDEN = (
    "Small groups: {count} values computed from fewer than {size} rows of data about people "
    "were hidden (shown as NaN), to protect the people in them. Report them as too few to "
    "show; never estimate or work them out from other figures."
)
_TABLES_NEED_SUCCESS = "Tables are saved only by runs that finish without an error."
_NO_SAVING = "Tables cannot be saved here."
_RESTARTED = (
    "Note: the Python session was restarted before this run (the previous run timed out or "
    "crashed). Variables from earlier runs are gone; the datasets are loaded again."
)


class ToolError(Exception):
    """A problem the model caused and can fix (unknown dataset name, failing code)."""


class AgentToolbox:
    def __init__(
        self,
        datasets: Sequence[AgentDataset],
        files: DatasetFiles,
        session: ExecutionSession,
        record_artifact: RecordArtifact,
        emit: EmitEvent,
        settings: Settings,
        save_table: SaveTable | None = None,
        min_group_size: int = 0,
    ) -> None:
        """``min_group_size`` > 0 hides aggregates over fewer rows of the datasets that hold
        personal data (one row per person, claim or policy): see SmallGroupRule."""
        self._datasets = list(datasets)
        self._save_table = save_table
        self._min_group_size = min_group_size
        self._files = files
        self._session = session
        self._record_artifact = record_artifact
        self._emit = emit
        self._settings = settings
        self.trace: list[dict[str, Any]] = []
        self.artifact_ids: list[uuid.UUID] = []
        self.successful_code_runs = 0
        self.outputs: dict[str, str] = {}
        """Each call's output as the model saw it, by call id (the trace keeps less)."""
        self._code_runs: list[str] = []
        """The code that ran successfully, in order (replayed to resume an answer)."""
        self._pending_note: str | None = None
        """Said with the next run's output (a resume that could not rebuild the session)."""
        self.clarification: dict[str, Any] | None = None
        """The question the model asked the user (``ask_user``), ending the turn."""

    def snapshot(self) -> dict[str, Any]:
        """The toolbox's progress, JSON-serialisable, for an answer's checkpoint."""
        return {
            "trace": self.trace,
            "outputs": self.outputs,
            "artifact_ids": [str(a) for a in self.artifact_ids],
            "successful_code_runs": self.successful_code_runs,
            "code_runs": self._code_runs,
            "clarification": self.clarification,
            "used_datasets": sorted(str(d) for d in self._files.used),
        }

    def restore(self, snapshot: dict[str, Any]) -> None:
        self.trace = list(snapshot.get("trace") or [])
        self.outputs = dict(snapshot.get("outputs") or {})
        self.artifact_ids = [uuid.UUID(a) for a in snapshot.get("artifact_ids") or []]
        self.successful_code_runs = int(snapshot.get("successful_code_runs") or 0)
        self._code_runs = [str(code) for code in snapshot.get("code_runs") or []]
        self.clarification = snapshot.get("clarification")
        self._files.used |= {uuid.UUID(d) for d in snapshot.get("used_datasets") or []}

    async def replay(self) -> bool:
        """Re-run the code that succeeded before, in order, to rebuild the session's
        variables for a resumed answer. Output and charts are dropped: already shown.

        False when a run fails; the model is then told, with its next run's output, that
        earlier variables may be missing.
        """
        timeout_s = self._settings.executor_timeout_s
        for code in self._code_runs:
            paths = await self._files.for_code(code, self._datasets)
            result = await self._session.execute(code, paths, timeout_s, self._small_groups())
            if not result.ok:
                logger.warning("agent_replay_failed", runs=len(self._code_runs))
                self._pending_note = _NOT_REBUILT
                return False
        return True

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
                    "pd, np and plt are imported. Variables you define persist into later "
                    "run_python calls in this answer. Returns printed output (and the value of "
                    "a trailing expression), errors, and created charts."
                ),
                parameters={
                    "type": "object",
                    "properties": {"code": {"type": "string", "description": "Python code."}},
                    "required": ["code"],
                },
                async_function=self.run_python,
            ),
            Tool(
                name=ASK_USER,
                description=(
                    "Ask the user one clarifying question, when readings of the request would "
                    "give different answers and neither the data, the glossary nor the "
                    "conversation settles it. Ends your turn: the user picks an option (or "
                    "writes their own) and their reply comes as the next message."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "question": {
                            "type": "string",
                            "description": "One short question, in the user's terms.",
                        },
                        "options": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 2,
                            "maxItems": MAX_OPTIONS,
                            "description": "The readings to choose from, each a short reply.",
                        },
                    },
                    "required": ["question", "options"],
                },
                async_function=self.ask_user,
            ),
        ]

    async def list_datasets(self) -> str:
        return await self._invoke("list_datasets", {}, self._list_datasets)

    async def describe_dataset(self, dataset: str) -> str:
        return await self._invoke(
            "describe_dataset", {"dataset": dataset}, lambda _: self._describe(dataset)
        )

    async def ask_user(self, question: str, options: list[str]) -> str:
        """Record the question that ends the turn. Not a step the user needs to see: the
        question is the answer. Invalid input raises, so the turn does not end on it."""
        asked = " ".join(question.split())[:_QUESTION_CHARS]
        choices = list(dict.fromkeys(o.strip()[:_OPTION_CHARS] for o in options if o.strip()))
        if not asked or not 2 <= len(choices) <= MAX_OPTIONS:
            raise ToolError(f"Give one question and 2 to {MAX_OPTIONS} different options.")
        self.clarification = {"question": asked, "options": choices}
        return "The question is shown to the user with its options. Their reply comes next."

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
                    **(_saved_note(d) if d.saved else {}),
                }
                for d in self._datasets
            ],
            ensure_ascii=False,
        )

    async def _describe(self, reference: str) -> str:
        wanted = reference.strip()
        for dataset in self._datasets:
            if wanted in (dataset.variable, dataset.name):
                notes: dict[str, Any] = (
                    {"column_descriptions": dataset.column_notes} if dataset.column_notes else {}
                )
                if dataset.saved:
                    notes.update(_saved_note(dataset))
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
        result = await self._session.execute(
            code, paths, self._settings.executor_timeout_s, self._small_groups()
        )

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

        sections = [_RESTARTED] if result.session_restarted else []
        if self._pending_note and not result.session_restarted:
            sections.append(self._pending_note)
        self._pending_note = None
        if result.note:
            sections.append(result.note)
        # Before the output: a stored step keeps only the start of a long output.
        if result.hidden_values:
            sections.append(_HIDDEN.format(count=result.hidden_values, size=self._min_group_size))
        if result.tables:
            sections.append(await self._keep_tables(result, call_id))
        if result.stdout:
            suffix = "\n[output truncated]" if result.output_truncated else ""
            sections.append(f"Output:\n{result.stdout.rstrip()}{suffix}")
        if created:
            sections.append("Charts created and shown to the user: " + ", ".join(created))
        if result.error:
            sections.append(f"Error:\n{result.error}")
            raise ToolError("\n\n".join(sections))
        self.successful_code_runs += 1
        self._code_runs.append(code)
        return "\n\n".join(sections) or "The code ran successfully and printed nothing."

    def _small_groups(self) -> SmallGroupRule | None:
        """The rule for this answer's runs: datasets with personal-data columns are about
        people (a row per person, claim or policy)."""
        if self._min_group_size <= 0:
            return None
        people = frozenset(d.variable for d in self._datasets if pii_columns(d.profile))
        return SmallGroupRule(self._min_group_size, people) if people else None

    async def _keep_tables(self, result: ExecutionResult, call_id: str) -> str:
        """Store the tables a run saved; what happened, in words for the model.

        Only successful runs keep tables: a run that failed may have saved half-made ones.
        A kept table is not added to this answer's datasets (the code still has the
        DataFrame it saved); later answers load it under its variable.
        """
        names = ", ".join(t.name for t in result.tables)
        if not result.ok:
            return f"Tables not saved ({names}): {_TABLES_NEED_SUCCESS}"
        if self._save_table is None:
            return f"Tables not saved ({names}): {_NO_SAVING}"
        lines = []
        for table in result.tables:
            try:
                saved = await self._save_table(table, frozenset(self._files.used))
            except TableNotSavedError as exc:
                lines.append(f"- {table.name}: not saved. {exc}")
                continue
            variable = self._kept(saved)
            personal = (
                f" Personal data columns (masked like any dataset's): "
                f"{', '.join(saved.personal_data)}."
                if saved.personal_data
                else ""
            )
            lines.append(
                f"- {table.name}: saved as {variable} ({saved.row_count:,} rows, "
                f"{saved.column_count} columns) for later questions in this conversation."
                + personal
            )
            await self._emit(
                TableSavedEvent(
                    call_id=call_id,
                    table_id=saved.id,
                    name=saved.name,
                    variable=variable,
                    rows=saved.row_count,
                    columns=saved.column_count,
                    personal_data=saved.personal_data,
                )
            )
        return "Tables:\n" + "\n".join(lines)

    def _kept(self, saved: SavedTable) -> str:
        """The variable later answers will load ``saved`` as.

        When it replaces a table this answer already lists, the listing points at the new
        version: the old one's file is gone. (Code that already loaded the variable keeps
        what it loaded.)
        """
        for index, view in enumerate(self._datasets):
            if view.saved and view.name == saved.name:
                self._datasets[index] = dataclasses.replace(
                    view,
                    id=saved.id,
                    row_count=saved.row_count,
                    column_count=saved.column_count,
                    profile=saved.profile,
                    parquet_key=saved.parquet_storage_key,
                    description=saved.description,
                    sources=frozenset(self._files.used),
                )
                self._files.forget(view.variable)
                return view.variable
        return variable_for(saved.name, {d.variable for d in self._datasets})


def _saved_note(dataset: AgentDataset) -> dict[str, Any]:
    """How a saved table is told apart from the user's own datasets."""
    note: dict[str, Any] = {"saved_in_this_conversation": True}
    if dataset.description:
        note["description"] = dataset.description
    return note


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = f"\n[... truncated {len(text) - limit} characters]"
    return text[: max(limit - len(marker), 0)] + marker

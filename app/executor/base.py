"""The code-execution interface shared by every executor implementation."""

import contextlib
import dataclasses
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ArtifactFile:
    """A file the code produced, such as a chart. Held in memory: artifacts are capped."""

    filename: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class TableFile:
    """A table the code saved with ``save_table`` for later questions: Parquet bytes."""

    name: str
    """Lower case letters, digits and underscores (checked by the executor)."""
    description: str
    data: bytes


@dataclass(frozen=True, slots=True)
class SmallGroupRule:
    """Hide aggregates computed over fewer than ``min_size`` rows of the datasets in
    ``person_level`` (their rows are about people). See SmallGroups in runner.py."""

    min_size: int
    person_level: frozenset[str]
    """Variables of the datasets whose rows are about people."""

    MAX_SIZE = 100

    def to_request(self) -> dict[str, object]:
        return {"min_size": self.min_size, "person_level": sorted(self.person_level)}

    @classmethod
    def from_request(cls, value: object) -> "SmallGroupRule | None":
        """Parse a request's rule; raises ``ValueError`` when it is malformed."""
        if value is None:
            return None
        if not isinstance(value, dict):
            raise ValueError("small_groups must be an object")
        size = value.get("min_size")
        variables = value.get("person_level", [])
        if not isinstance(size, int) or isinstance(size, bool) or not 0 <= size <= cls.MAX_SIZE:
            raise ValueError("min_size must be an integer from 0 to 100")
        if not isinstance(variables, list) or not all(
            isinstance(v, str) and v.isidentifier() for v in variables
        ):
            raise ValueError("person_level must be a list of variable names")
        return cls(size, frozenset(variables))


@dataclass(frozen=True, slots=True)
class ExecutionResult:
    stdout: str
    error: str | None = None
    artifacts: list[ArtifactFile] = field(default_factory=list)
    tables: list[TableFile] = field(default_factory=list)
    timed_out: bool = False
    output_truncated: bool = False
    session_restarted: bool = False
    """The session's Python process was replaced before this run (the previous one timed
    out or crashed): variables from earlier runs are gone, the datasets are loaded again."""
    note: str | None = None
    """What the session wants the model to know about it (for example that variables do not
    persist), kept apart from what the code printed."""
    hidden_values: int = 0
    """Values the small-group rule hid from this run's results (SmallGroupRule)."""

    @property
    def ok(self) -> bool:
        return self.error is None


class ExecutionSession(Protocol):
    """Runs code for one answer; variables may persist from run to run."""

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        """Run ``code`` with each dataset loaded as a DataFrame.

        ``datasets`` maps a Python variable name to a local Parquet file; a session loads
        each one once, so later runs may name only new ones. Failures in the code
        (exceptions, timeouts, crashes) are reported in the result, never raised.
        ``small_groups`` hides aggregates over too few people (None: nothing is hidden).
        """
        ...


class CodeExecutor(Protocol):
    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        """Run ``code`` in a fresh process with each dataset loaded as a DataFrame.

        ``datasets`` maps a Python variable name to a local Parquet file. Failures in the
        code (exceptions, timeouts, crashes) are reported in the result, never raised.
        ``small_groups`` hides aggregates over too few people (None: nothing is hidden).
        """
        ...

    def session(self) -> contextlib.AbstractAsyncContextManager[ExecutionSession]:
        """A session for the runs of one answer, closed (and cleaned up) on exit."""
        ...


class StatelessSession:
    """A session over an executor that cannot keep state: every run starts afresh.

    Used when no real session is available. Each run gets every dataset named so far,
    and the first run says that variables will not persist.
    """

    NOTE = (
        "Note: variables do not persist between run_python calls in this answer; "
        "each run starts afresh with the datasets loaded."
    )

    def __init__(self, executor: CodeExecutor) -> None:
        self._executor = executor
        self._datasets: dict[str, Path] = {}
        self._noted = False

    async def execute(
        self,
        code: str,
        datasets: Mapping[str, Path],
        timeout_s: float,
        small_groups: SmallGroupRule | None = None,
    ) -> ExecutionResult:
        self._datasets.update(datasets)
        result = await self._executor.execute(code, dict(self._datasets), timeout_s, small_groups)
        if self._noted:
            return result
        self._noted = True
        return dataclasses.replace(result, note=self.NOTE)


@contextlib.asynccontextmanager
async def stateless_session(executor: CodeExecutor) -> AsyncIterator[ExecutionSession]:
    yield StatelessSession(executor)

"""The code-execution interface shared by every executor implementation."""

from collections.abc import Mapping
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
class ExecutionResult:
    stdout: str
    error: str | None = None
    artifacts: list[ArtifactFile] = field(default_factory=list)
    timed_out: bool = False
    output_truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None


class CodeExecutor(Protocol):
    async def execute(
        self, code: str, datasets: Mapping[str, Path], timeout_s: float
    ) -> ExecutionResult:
        """Run ``code`` with each dataset loaded as a DataFrame.

        ``datasets`` maps a Python variable name to a local Parquet file. Failures in the
        code (exceptions, timeouts, crashes) are reported in the result, never raised.
        """
        ...

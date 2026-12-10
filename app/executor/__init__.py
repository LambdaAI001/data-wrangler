"""Running agent-written Python code against datasets.

Callers depend only on :class:`CodeExecutor`. Phase 1 ships
:class:`~app.executor.subprocess.SubprocessExecutor`; Phase 2 replaces it with a container
sandbox behind the same interface.
"""

from app.executor.base import (
    ArtifactFile,
    CodeExecutor,
    ExecutionResult,
    ExecutionSession,
    SmallGroupRule,
    StatelessSession,
    TableFile,
    stateless_session,
)

__all__ = [
    "ArtifactFile",
    "CodeExecutor",
    "ExecutionResult",
    "ExecutionSession",
    "SmallGroupRule",
    "StatelessSession",
    "TableFile",
    "stateless_session",
]

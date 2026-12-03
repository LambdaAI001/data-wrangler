"""Shared limits for executor tests (small caps so limits are easy to hit)."""

from app.executor.subprocess import ExecutorLimits

LIMITS = ExecutorLimits(
    memory_bytes=2048 * 1024 * 1024,
    max_output_chars=2_000,
    max_artifacts=2,
    max_artifact_bytes=5 * 1024 * 1024,
)

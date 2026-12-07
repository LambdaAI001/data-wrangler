"""Stopping a turn when the user asks: the agent is cancelled, mid model call included.

The API sets a stop flag for the turn (see ``TurnEvents.request_stop``); while the agent
works, a watcher checks it every ``poll_s`` seconds and cancels the run. Cancelling stops
further model calls and so further spending. A code run already in the sandbox finishes
there on its own; its result is discarded.
"""

from collections.abc import Awaitable, Callable

import anyio
import structlog

from app.agent.service import AgentOutcome

logger = structlog.get_logger(__name__)

StopCheck = Callable[[], Awaitable[bool]]


async def answer_unless_stopped(
    answer: Callable[[], Awaitable[AgentOutcome]], stop_requested: StopCheck, poll_s: float
) -> AgentOutcome | None:
    """The agent's outcome, or None when the user stopped the turn first."""
    outcome: AgentOutcome | None = None
    failure: Exception | None = None
    async with anyio.create_task_group() as group:

        async def watch() -> None:
            # The flag is set by another process (the API), so it is polled.
            while not await _stop_requested(stop_requested):  # noqa: ASYNC110
                await anyio.sleep(poll_s)
            logger.info("turn_stopped_by_user")
            group.cancel_scope.cancel()

        group.start_soon(watch)
        try:
            outcome = await answer()
        except Exception as exc:  # noqa: BLE001  (re-raised below, outside the task group)
            failure = exc
        group.cancel_scope.cancel()
    if failure is not None:
        raise failure
    return outcome


async def _stop_requested(check: StopCheck) -> bool:
    """A failing check (Redis briefly unavailable) never stops or fails the answer."""
    try:
        return await check()
    except Exception as exc:  # noqa: BLE001
        logger.warning("turn_stop_check_failed", error_type=type(exc).__name__)
        return False

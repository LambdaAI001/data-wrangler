"""Stopping a turn: the watcher cancels the agent when the stop flag is set."""

from typing import cast

import anyio
import pytest

from app.agent.service import AgentOutcome
from app.services.turn_stop import answer_unless_stopped

pytestmark = pytest.mark.anyio

OUTCOME = cast(AgentOutcome, object())


async def _never() -> bool:
    return False


async def _now() -> bool:
    return True


async def test_answer_comes_back_when_nobody_stops_it() -> None:
    async def answer() -> AgentOutcome:
        return OUTCOME

    assert await answer_unless_stopped(answer, _never, poll_s=0.01) is OUTCOME


async def test_stop_cancels_a_running_answer() -> None:
    cancelled = False

    async def slow() -> AgentOutcome:
        nonlocal cancelled
        try:
            await anyio.sleep(30)
        except anyio.get_cancelled_exc_class():
            cancelled = True
            raise
        return OUTCOME

    checks = 0

    async def after_two_checks() -> bool:
        nonlocal checks
        checks += 1
        return checks >= 2

    with anyio.fail_after(5):
        assert await answer_unless_stopped(slow, after_two_checks, poll_s=0.01) is None
    assert cancelled


async def test_agent_errors_are_raised_as_they_are() -> None:
    async def failing() -> AgentOutcome:
        raise ValueError("model said no")

    with pytest.raises(ValueError, match="model said no"):
        await answer_unless_stopped(failing, _never, poll_s=0.01)


async def test_a_failing_stop_check_never_stops_the_answer() -> None:
    async def broken() -> bool:
        raise ConnectionError("redis down")

    async def answer() -> AgentOutcome:
        await anyio.sleep(0.05)
        return OUTCOME

    assert await answer_unless_stopped(answer, broken, poll_s=0.01) is OUTCOME


async def test_stop_before_the_answer_starts_working() -> None:
    async def slow() -> AgentOutcome:
        await anyio.sleep(30)
        return OUTCOME

    with anyio.fail_after(5):
        assert await answer_unless_stopped(slow, _now, poll_s=0.01) is None

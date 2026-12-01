"""Long-running work that must outlive the request that started it (agent runs)."""

from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import structlog
from anyio.abc import TaskGroup

logger = structlog.get_logger(__name__)


class BackgroundTasks:
    """Runs tasks in the application's task group, created in the lifespan.

    A failing task is logged and never takes the task group (and so the app) down. On
    shutdown, running tasks get a grace period to finish before they are cancelled.
    """

    def __init__(self, task_group: TaskGroup) -> None:
        self._task_group = task_group
        self._active = 0
        self._idle = anyio.Event()
        self._idle.set()

    @property
    def active(self) -> int:
        return self._active

    def spawn(self, function: Callable[..., Awaitable[Any]], *args: Any, name: str) -> None:
        if self._active == 0:
            self._idle = anyio.Event()
        self._active += 1
        self._task_group.start_soon(self._guard, function, args, name, name=name)

    async def _guard(
        self, function: Callable[..., Awaitable[Any]], args: tuple[Any, ...], name: str
    ) -> None:
        try:
            await function(*args)
        except Exception:
            logger.exception("background_task_failed", task=name)
        finally:
            self._active -= 1
            if self._active == 0:
                self._idle.set()

    async def shutdown(self, grace_s: float) -> None:
        with anyio.move_on_after(grace_s):
            await self._idle.wait()
        if self._active:
            logger.warning("background_tasks_cancelled", count=self._active)
        self._task_group.cancel_scope.cancel()

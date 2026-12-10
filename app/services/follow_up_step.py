"""After an answer: suggest follow-up questions, and account for what that cost.

The suggestion call spends tokens, so they are added to the answer's own usage and
cost, which is what workspace usage reports and budgets sum. Best effort throughout:
no failure here ever fails the answer.
"""

import dataclasses
import uuid
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import Any

import anyio
import structlog
from sqlalchemy import func, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.agent.follow_ups import FollowUps, FollowUpSuggester
from app.agent.service import AgentOutcome
from app.core.config import Settings
from app.core.errors import AppError
from app.core.metrics import LLM_COST, LLM_TOKENS
from app.db.models import Message
from app.services.conversations import Turn
from app.services.usage import UsageService, estimate_cost

logger = structlog.get_logger(__name__)

# First suggestion after an answer cut short by the step limit. The next turn gets notes on
# the code that ran, so the analysis picks up where it stopped.
CONTINUE_QUESTION = "Continue the analysis from where you stopped."

SendEvent = Callable[[str, dict[str, Any]], Awaitable[None]]


class FollowUpStep:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        suggester: FollowUpSuggester,
        settings: Settings,
    ) -> None:
        self._session_factory = session_factory
        self._suggester = suggester
        self._settings = settings

    async def run(
        self, turn: Turn, outcome: AgentOutcome, message_id: uuid.UUID, send: SendEvent
    ) -> None:
        """Suggest next questions, record their cost, save and stream them."""
        if not outcome.answer.strip():
            return
        if not outcome.verified:
            return  # "thanks", a reworded answer, a refusal: nothing to suggest next
        if self._settings.privacy_enabled and outcome.privacy is None:
            return  # never send unmasked text to the model
        if await self._budget_spent(turn.workspace_id):
            logger.info("follow_ups_skipped", reason="budget")
            return
        try:
            with anyio.fail_after(self._settings.follow_ups_timeout_s):
                result = await self._suggester.suggest(
                    turn.question,
                    outcome.answer,
                    [d.name for d in turn.datasets],
                    outcome.privacy.vault if outcome.privacy else None,
                )
        except Exception as exc:  # noqa: BLE001  (suggestions are optional)
            logger.warning("follow_ups_failed", error=repr(exc))
            return
        if outcome.partial:
            others = [q for q in result.questions if q != CONTINUE_QUESTION]
            questions = [CONTINUE_QUESTION, *others][: max(len(result.questions), 1)]
            result = dataclasses.replace(result, questions=questions)
        if not await self._save(message_id, result, outcome.model):
            return
        if result.questions:
            await send("follow_ups", {"message_id": str(message_id), "questions": result.questions})

    async def _budget_spent(self, workspace_id: uuid.UUID) -> bool:
        try:
            async with self._session_factory() as session:
                await UsageService(session).check_budget(workspace_id)
        except AppError:
            return True
        return False

    async def _save(self, message_id: uuid.UUID, result: FollowUps, answer_model: str) -> bool:
        """Store the questions and add the call's tokens and cost to the answer's."""
        model = result.model or answer_model
        usage = result.usage
        values: dict[str, Any] = {
            "prompt_tokens": func.coalesce(Message.prompt_tokens, 0) + usage.prompt_tokens,
            "completion_tokens": func.coalesce(Message.completion_tokens, 0)
            + usage.completion_tokens,
            "cached_prompt_tokens": func.coalesce(Message.cached_prompt_tokens, 0)
            + usage.cached_prompt_tokens,
            "cache_write_tokens": func.coalesce(Message.cache_write_tokens, 0)
            + usage.cache_write_tokens,
        }
        if result.questions:
            values["follow_ups"] = result.questions
        cost = estimate_cost(self._settings, model, usage)
        if cost is not None:
            values["cost_usd"] = func.coalesce(Message.cost_usd, Decimal(0)) + cost
        try:
            async with self._session_factory() as session:
                await session.execute(
                    update(Message).where(Message.id == message_id).values(**values)
                )
                await session.commit()
        except Exception:
            logger.exception("follow_ups_save_failed")
            return False
        LLM_TOKENS.add(usage.prompt_tokens, {"model": model, "type": "prompt"})
        LLM_TOKENS.add(usage.completion_tokens, {"model": model, "type": "completion"})
        if cost is not None:
            LLM_COST.add(float(cost), {"model": model})
        return True

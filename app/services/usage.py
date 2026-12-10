"""LLM usage: cost estimates, monthly token budgets and usage reports."""

import enum
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.usage import TokenUsage
from app.auth.context import WorkspaceContext
from app.auth.permissions import Permission
from app.core.config import Settings
from app.core.errors import AppError, BadRequestError, NotFoundError
from app.core.metrics import REFUSALS
from app.db.models import Conversation, Message, MessageRole, Workspace
from app.services.audit import AuditLog

_MILLION = Decimal(1_000_000)


def estimate_cost(settings: Settings, model: str | None, usage: TokenUsage) -> Decimal | None:
    """USD cost from the configured price of ``model``; None when it has no price.

    Cached and cache-written prompt tokens use their own prices when set, and the input
    price otherwise (so an estimate never comes out below the bill).
    """
    price = settings.llm_prices.get(model or "")
    if price is None:
        return None
    cached = price.cached_input_per_million
    written = price.cache_write_per_million
    cost = (
        _priced(usage.uncached_prompt_tokens, price.input_per_million)
        + _priced(usage.cached_prompt_tokens, price.input_per_million if cached is None else cached)
        + _priced(usage.cache_write_tokens, price.input_per_million if written is None else written)
        + _priced(usage.completion_tokens, price.output_per_million)
    ) / _MILLION
    return cost.quantize(Decimal("0.000001"))


def _priced(tokens: int, per_million: float) -> Decimal:
    return Decimal(tokens) * Decimal(str(per_million))


class BudgetExceededError(AppError):
    status_code = 429
    code = "budget_exceeded"

    def __init__(self, used: int, budget: int, now: datetime) -> None:
        super().__init__(
            "This workspace has used its monthly token budget. "
            "An owner can raise it, or it resets at the start of next month (UTC).",
            details={"used_tokens": used, "monthly_token_budget": budget},
        )
        self.headers = {"Retry-After": str(int((_next_month(now) - now).total_seconds()))}


class GroupBy(enum.StrEnum):
    DAY = "day"
    USER = "user"
    MODEL = "model"


@dataclass(frozen=True, slots=True)
class UsageRow:
    key: str | None
    answers: int
    prompt_tokens: int
    completion_tokens: int
    cost_usd: Decimal | None
    unpriced_answers: int
    cached_prompt_tokens: int = 0


@dataclass(frozen=True, slots=True)
class UsageReport:
    start: date
    end: date
    total: UsageRow
    groups: list[UsageRow]
    monthly_token_budget: int | None
    used_this_month: int


class UsageService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def check_budget(self, workspace_id: uuid.UUID) -> None:
        """Refuse a new question once the workspace's monthly budget is spent.

        A soft limit: answers already running finish, so usage can overshoot slightly.
        """
        budget = await self._session.scalar(
            select(Workspace.monthly_token_budget).where(Workspace.id == workspace_id)
        )
        if budget is None:
            return
        now = datetime.now(UTC)
        used = await self.tokens_since(workspace_id, _month_start(now))
        if used >= budget:
            REFUSALS.add(1, {"reason": "budget"})
            raise BudgetExceededError(used, budget, now)

    async def tokens_since(self, workspace_id: uuid.UUID, since: datetime) -> int:
        total = await self._session.scalar(
            select(
                func.coalesce(
                    func.sum(
                        func.coalesce(Message.prompt_tokens, 0)
                        + func.coalesce(Message.completion_tokens, 0)
                    ),
                    0,
                )
            ).where(
                Message.workspace_id == workspace_id,
                Message.role == MessageRole.ASSISTANT,
                Message.created_at >= since,
            )
        )
        return int(total or 0)

    async def report(
        self, context: WorkspaceContext, start: date, end: date, group_by: GroupBy
    ) -> UsageReport:
        """Usage of answers created from ``start`` up to and including ``end`` (UTC days)."""
        context.require(Permission.USAGE_READ)
        if end < start:
            raise BadRequestError("The end date is before the start date.")
        if (end - start).days > 366:
            raise BadRequestError("Report at most one year at a time.")

        key = {
            GroupBy.DAY: cast(func.timezone("UTC", Message.created_at), Date),
            GroupBy.USER: Conversation.created_by,
            GroupBy.MODEL: Message.model,
        }[group_by]
        tokens_in = func.coalesce(func.sum(Message.prompt_tokens), 0)
        tokens_out = func.coalesce(func.sum(Message.completion_tokens), 0)
        tokens_cached = func.coalesce(func.sum(Message.cached_prompt_tokens), 0)
        unpriced = func.count().filter(Message.cost_usd.is_(None))
        statement = (
            select(
                key,
                func.count(),
                tokens_in,
                tokens_out,
                func.sum(Message.cost_usd),
                unpriced,
                tokens_cached,
            )
            .join(Conversation, Conversation.id == Message.conversation_id)
            .where(
                Message.workspace_id == context.id,
                Message.role == MessageRole.ASSISTANT,
                Message.error_message.is_(None),
                Message.created_at >= _day_start(start),
                Message.created_at < _day_start(end + timedelta(days=1)),
            )
            .group_by(key)
            .order_by(key)
        )
        groups = [
            UsageRow(
                key=None if row[0] is None else str(row[0]),
                answers=int(row[1]),
                prompt_tokens=int(row[2] or 0),
                completion_tokens=int(row[3] or 0),
                cost_usd=row[4],
                unpriced_answers=int(row[5]),
                cached_prompt_tokens=int(row[6] or 0),
            )
            for row in (await self._session.execute(statement)).all()
        ]
        priced = [g.cost_usd for g in groups if g.cost_usd is not None]
        total = UsageRow(
            key=None,
            answers=sum(g.answers for g in groups),
            prompt_tokens=sum(g.prompt_tokens for g in groups),
            completion_tokens=sum(g.completion_tokens for g in groups),
            cost_usd=sum(priced, Decimal(0)) if priced else None,
            unpriced_answers=sum(g.unpriced_answers for g in groups),
            cached_prompt_tokens=sum(g.cached_prompt_tokens for g in groups),
        )
        budget = await self._session.scalar(
            select(Workspace.monthly_token_budget).where(Workspace.id == context.id)
        )
        used = await self.tokens_since(context.id, _month_start(datetime.now(UTC)))
        return UsageReport(start, end, total, groups, budget, used)

    async def update_workspace(
        self,
        context: WorkspaceContext,
        *,
        name: str | None,
        budget: int | None,
        set_budget: bool,
        min_group_size: int | None = None,
        set_min_group_size: bool = False,
    ) -> Workspace:
        """Rename the workspace and/or set (or clear, with None) its monthly budget and its
        minimum group size (None: the deployment's default)."""
        context.require(Permission.WORKSPACE_MANAGE)
        workspace = await self._session.get(Workspace, context.id)
        if workspace is None:
            raise NotFoundError("Workspace not found.")
        changes: dict[str, object] = {}
        if name is not None and name.strip() != workspace.name:
            changes["name"] = {"from": workspace.name, "to": name.strip()[:200]}
            workspace.name = name.strip()[:200]
        if set_budget and budget != workspace.monthly_token_budget:
            changes["monthly_token_budget"] = {"from": workspace.monthly_token_budget, "to": budget}
            workspace.monthly_token_budget = budget
        if set_min_group_size and min_group_size != workspace.min_group_size:
            changes["min_group_size"] = {"from": workspace.min_group_size, "to": min_group_size}
            workspace.min_group_size = min_group_size
        if changes:
            AuditLog(self._session).record_for(
                context, "workspace.updated", "workspace", context.id, changes
            )
        await self._session.commit()
        return workspace


def _month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _next_month(now: datetime) -> datetime:
    start = _month_start(now)
    return (start + timedelta(days=32)).replace(day=1)


def _day_start(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)

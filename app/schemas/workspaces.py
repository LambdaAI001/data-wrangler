"""Identity, workspace and membership API models."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import WorkspaceRole


class WorkspaceRead(BaseModel):
    id: uuid.UUID
    name: str
    role: WorkspaceRole
    monthly_token_budget: int | None = None
    min_group_size: int | None = Field(
        default=None,
        description="Aggregates over fewer rows than this of data about people are hidden; "
        "0 turns this off. None: the deployment's default.",
    )
    created_at: datetime


class WorkspaceUpdate(BaseModel):
    """Only the fields sent are changed; send ``monthly_token_budget: null`` to remove it,
    or ``min_group_size: null`` to go back to the deployment's default."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    monthly_token_budget: int | None = Field(default=None, ge=0)
    min_group_size: int | None = Field(
        default=None,
        ge=0,
        le=100,
        description="Hide aggregates over fewer rows than this of data about people (0: off).",
    )


class MeRead(BaseModel):
    id: uuid.UUID
    email: str | None
    name: str | None
    workspaces: list[WorkspaceRead]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class MemberRead(BaseModel):
    user_id: uuid.UUID
    email: str | None
    name: str | None
    role: WorkspaceRole
    joined_at: datetime


class MemberCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: WorkspaceRole = WorkspaceRole.MEMBER


class MemberUpdate(BaseModel):
    role: WorkspaceRole


class AuditEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    created_at: datetime
    actor_id: uuid.UUID | None
    action: str
    resource_type: str
    resource_id: str | None
    request_id: str | None
    ip_address: str | None
    user_agent: str | None
    details: dict[str, Any]


class UsageRowRead(BaseModel):
    key: str | None
    answers: int
    prompt_tokens: int
    completion_tokens: int
    cached_prompt_tokens: int = 0
    """Part of ``prompt_tokens`` served from the providers' prompt caches."""
    cost_usd: Decimal | None
    unpriced_answers: int
    """Answers from models without a configured price (not included in ``cost_usd``)."""


class UsageReportRead(BaseModel):
    start: date
    end: date
    group_by: str
    total: UsageRowRead
    groups: list[UsageRowRead]
    monthly_token_budget: int | None
    used_this_month: int

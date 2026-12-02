"""Conversation API models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import MessageRole


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    dataset_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="Datasets the agent may use. Empty means every ready dataset in the workspace.",
        max_length=100,
    )


class MessageCreate(BaseModel):
    content: str = Field(min_length=1)


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: MessageRole
    content: str
    tool_calls: list[dict[str, Any]] | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    latency_ms: int | None
    cost_usd: Decimal | None
    error_message: str | None
    artifact_ids: list[uuid.UUID] = Field(default_factory=list)
    created_at: datetime


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    dataset_ids: list[uuid.UUID]
    created_at: datetime
    updated_at: datetime


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str | None
    message_count: int
    created_at: datetime
    last_activity_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationSummary]
    total: int
    limit: int
    offset: int


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]

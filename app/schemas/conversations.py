"""Conversation API models."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import MessageRole


class ConversationCreate(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    dataset_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="Datasets the agent may use. Empty means every ready dataset in the workspace.",
        max_length=100,
    )


class ConversationUpdate(BaseModel):
    """Only the fields sent change."""

    title: str | None = Field(default=None, min_length=1, max_length=255)
    pinned: bool | None = Field(default=None, description="Pin it to the top of your list.")


class MessageCreate(BaseModel):
    content: str = Field(min_length=1)
    mode: Literal["quick", "deep"] = Field(
        default="quick",
        description="deep: plan first, more steps, and a self-review before answering.",
    )


class FeedbackWrite(BaseModel):
    rating: Literal[1, -1] = Field(description="1: helpful; -1: not helpful.")
    comment: str | None = Field(default=None, max_length=2000)


class FeedbackRead(BaseModel):
    rating: Literal[1, -1]
    comment: str | None


class MessageRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    role: MessageRole
    content: str
    tool_calls: list[dict[str, Any]] | None
    model: str | None
    prompt_tokens: int | None
    completion_tokens: int | None
    cached_prompt_tokens: int | None = Field(
        default=None, description="Part of prompt_tokens served from the provider's cache."
    )
    latency_ms: int | None
    cost_usd: Decimal | None
    error_message: str | None
    artifact_ids: list[uuid.UUID] = Field(default_factory=list)
    follow_ups: list[str] | None = None
    analysis: dict[str, Any] | None = Field(
        default=None, description="Deep analysis only: the plan and the self-review."
    )
    clarification: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Set when Bella asked a clarifying question instead of answering: `question` "
            "(also the content) and `options`, replies the user can pick."
        ),
    )
    figures: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Where each figure in the answer came from: `sources` maps a figure to the "
            "tool call that printed it (or `context`), `unsupported` lists figures found "
            "in no output."
        ),
    )
    privacy: dict[str, Any] | None = Field(
        default=None,
        description="Personal data masked before the model saw it: counts by type, total.",
    )
    feedback: FeedbackRead | None = Field(
        default=None, description="Your own rating of this answer, if any."
    )
    created_at: datetime


class ConversationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str | None
    dataset_ids: list[uuid.UUID]
    pinned_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class ConversationSummary(BaseModel):
    id: uuid.UUID
    title: str | None
    message_count: int
    pinned_at: datetime | None = None
    created_at: datetime
    last_activity_at: datetime


class ConversationList(BaseModel):
    items: list[ConversationSummary]
    total: int
    limit: int
    offset: int


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]


class SavedTableRead(BaseModel):
    """A table Bella kept for later questions in the conversation (``save_table``)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str = Field(description="Later answers load it as df_<name>.")
    description: str
    row_count: int
    column_count: int
    columns: list[str] = Field(default_factory=list)
    personal_data: list[str] = Field(
        description="Personal data types found in its columns (masked before the model sees them)."
    )
    user_message_id: uuid.UUID | None = Field(
        description="The question whose answer saved (or last replaced) it."
    )
    created_at: datetime
    updated_at: datetime


class SavedTableList(BaseModel):
    items: list[SavedTableRead]

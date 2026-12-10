"""Conversations, the datasets they are scoped to, and their messages."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Table,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, WorkspaceOwnedMixin, string_enum

# Optional scoping: a conversation with no rows here sees every ready dataset in its workspace.
conversation_datasets = Table(
    "conversation_datasets",
    Base.metadata,
    Column(
        "conversation_id",
        ForeignKey("conversations.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "dataset_id",
        ForeignKey("datasets.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    ),
)


class Conversation(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """Private to its creator; workspace admins and owners can see every conversation."""

    __tablename__ = "conversations"

    title: Mapped[str | None] = mapped_column(String(255))
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    pinned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set when the creator pins it; pinned conversations list first."""


class MessageRole(enum.StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class Message(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """One user or assistant turn.

    Tool calls and their (truncated) results live on the assistant message as JSONB: they
    are read back as a trace, never queried relationally. ``position`` orders messages
    because ``now()`` is the transaction start time and can tie.
    """

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("conversation_id", "position"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[MessageRole] = mapped_column(
        string_enum(MessageRole, "message_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_calls: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(String(255))
    prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    completion_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_prompt_tokens: Mapped[int | None] = mapped_column(Integer)
    """Part of ``prompt_tokens`` served from the provider's prompt cache."""
    cache_write_tokens: Mapped[int | None] = mapped_column(Integer)
    """Part of ``prompt_tokens`` written to the provider's prompt cache."""
    latency_ms: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    """Estimated at answer time from the configured price of ``model``; None if unpriced."""
    error_message: Mapped[str | None] = mapped_column(Text)
    follow_ups: Mapped[list[str] | None] = mapped_column(JSONB)
    """Suggested next questions, generated after the answer; None when there are none."""
    analysis: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """Deep analysis only: ``{"mode": "deep", "plan": [...], "review": {"ok", "issues",
    "revised", "findings", "reviewer"}}`` (older answers lack the last two)."""
    figures: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    clarification: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """When Bella asked instead of answering: ``{"question", "options"}`` (``content`` is
    the question); the user's next message is the reply."""
    """Where each figure in the answer came from: ``{"sources": {figure: call id or
    "context"}, "unsupported": [figure, ...]}``; None when it states no checked figure."""
    privacy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    """Personal data masked before the model saw it: ``{"counts": {type: n}, "total": n}``.
    Counts only, never values. None when privacy protection was off."""


class MessageFeedback(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """A user's rating of one assistant answer: +1 helpful, -1 not; one per user and answer."""

    __tablename__ = "message_feedback"
    __table_args__ = (
        UniqueConstraint("message_id", "user_id"),
        CheckConstraint("rating IN (-1, 1)", name="rating"),
    )

    message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    comment: Mapped[str | None] = mapped_column(Text)

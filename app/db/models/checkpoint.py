"""Checkpoints of answers in progress, so another worker can finish an interrupted one."""

import uuid
from typing import Any

from sqlalchemy import ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, WorkspaceOwnedMixin


class TurnCheckpoint(TimestampMixin, WorkspaceOwnedMixin, Base):
    """The latest checkpoint of the answer to one question (see app.agent.checkpoint).

    Deleted when the answer is saved. It holds what the answer will store anyway (the
    code that ran and its output), until then.
    """

    __tablename__ = "turn_checkpoints"

    user_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)

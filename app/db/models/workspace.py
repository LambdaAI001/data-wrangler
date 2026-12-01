"""Workspace: the tenant boundary. Every tenant-owned table references it."""

from sqlalchemy import BigInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    monthly_token_budget: Mapped[int | None] = mapped_column(BigInteger)
    """LLM tokens (prompt + completion) the workspace may use per calendar month (UTC).
    None means unlimited."""

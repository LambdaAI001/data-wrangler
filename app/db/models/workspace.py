"""Workspace: the tenant boundary. Every tenant-owned table references it."""

from sqlalchemy import BigInteger, CheckConstraint, SmallInteger, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Workspace(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"
    __table_args__ = (CheckConstraint("min_group_size BETWEEN 0 AND 100", name="min_group_size"),)

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    monthly_token_budget: Mapped[int | None] = mapped_column(BigInteger)
    """LLM tokens (prompt + completion) the workspace may use per calendar month (UTC).
    None means unlimited."""
    min_group_size: Mapped[int | None] = mapped_column(SmallInteger)
    """Hide aggregates over fewer rows than this of data about people; 0 turns it off.
    None means the deployment's default (``privacy_min_group_size``)."""

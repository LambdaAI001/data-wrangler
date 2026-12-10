"""Tables Bella saved for later questions in a conversation (``save_table``)."""

import uuid
from typing import Any

from sqlalchemy import BigInteger, Column, ForeignKey, Integer, String, Table, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, WorkspaceOwnedMixin

# The datasets a saved table was computed from. Deleting a dataset deletes the tables made
# from it (app.services.saved_tables), so none keeps data its owner removed.
saved_table_sources = Table(
    "saved_table_sources",
    Base.metadata,
    Column(
        "saved_table_id",
        ForeignKey("saved_tables.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "dataset_id",
        ForeignKey("datasets.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    ),
)


class SavedTable(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """A table the agent kept for one conversation, loaded as ``df_<name>`` in its later
    answers. Read, profiled and scanned for personal data like an upload; deleted with its
    conversation or with any dataset it came from. Saving a name again replaces it."""

    __tablename__ = "saved_tables"
    __table_args__ = (UniqueConstraint("conversation_id", "name"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    description: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    parquet_storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    parquet_size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False)
    column_count: Mapped[int] = mapped_column(Integer, nullable=False)
    profile: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    user_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL"), index=True
    )
    """The question whose answer saved (or last replaced) it."""

    @property
    def personal_data(self) -> list[str]:
        """Personal data types the scan found in this table's columns."""
        columns = self.profile.get("columns") or []
        return sorted({str(c["pii"]) for c in columns if isinstance(c, dict) and c.get("pii")})

"""Uploaded datasets and their converted Parquet form."""

import enum
import uuid
from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, WorkspaceOwnedMixin, string_enum


class DatasetStatus(enum.StrEnum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    READY = "ready"
    FAILED = "failed"


class Dataset(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """One analysable table.

    An Excel workbook produces one Dataset per sheet. The sheets share ``upload_group_id``
    and ``original_storage_key``; the original file is removed with the last sibling.
    """

    __tablename__ = "datasets"
    __table_args__ = (Index("ix_datasets_workspace_id_created_at", "workspace_id", "created_at"),)

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(255), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sheet_name: Mapped[str | None] = mapped_column(String(255))
    upload_group_id: Mapped[uuid.UUID] = mapped_column(index=True, nullable=False)
    original_storage_key: Mapped[str | None] = mapped_column(String(1024))
    """The uploaded file. None for datasets imported from a database connection."""
    parquet_storage_key: Mapped[str | None] = mapped_column(String(1024))
    parquet_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    row_count: Mapped[int | None] = mapped_column(BigInteger)
    column_count: Mapped[int | None] = mapped_column(Integer)
    profile: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    column_notes: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    """What columns mean, written by people (``{column: description}``); shown to Bella."""
    status: Mapped[DatasetStatus] = mapped_column(
        string_enum(DatasetStatus, "dataset_status"),
        nullable=False,
        default=DatasetStatus.UPLOADED,
    )
    error_message: Mapped[str | None] = mapped_column(Text)
    connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("data_connections.id", ondelete="SET NULL"), index=True
    )
    """For imported datasets: where the data came from (refresh re-runs source_query)."""
    source_query: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )

    @property
    def personal_data(self) -> list[str]:
        """Personal data types the upload scan found in this dataset's columns."""
        columns = (self.profile or {}).get("columns") or []
        return sorted({str(c["pii"]) for c in columns if isinstance(c, dict) and c.get("pii")})

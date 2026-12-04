"""Dataset API models. Storage keys are internal and never exposed."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import DatasetStatus


class DatasetRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    original_filename: str
    content_type: str
    size_bytes: int
    sheet_name: str | None
    upload_group_id: uuid.UUID
    status: DatasetStatus
    connection_id: uuid.UUID | None = None
    """Set for datasets imported from a database connection."""
    row_count: int | None
    column_count: int | None
    error_message: str | None
    personal_data: list[str] = Field(
        default_factory=list,
        description="Personal data types in its columns (masked before reaching the AI model).",
    )
    created_at: datetime
    updated_at: datetime


class DatasetDetail(DatasetRead):
    """Includes the profile (column types, null counts, samples, numeric summary)."""

    profile: dict[str, Any] | None
    source_query: str | None = None
    column_notes: dict[str, str] | None = None
    """Column descriptions written by people; Bella reads them with the profile."""


class DatasetList(BaseModel):
    items: list[DatasetRead]
    total: int
    limit: int
    offset: int


class DatasetUploadResponse(BaseModel):
    """An upload yields one dataset per table: several for a multi-sheet workbook."""

    upload_group_id: uuid.UUID
    datasets: list[DatasetRead]

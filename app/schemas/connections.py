"""Database connection API models. Passwords are write-only: never returned."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import ConnectionKind


class ConnectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: ConnectionKind
    host: str = Field(min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535, description="Default for the kind.")
    database: str = Field(min_length=1, max_length=255)
    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=1024)
    options: dict[str, Any] = Field(
        default_factory=dict,
        description='Driver options, e.g. {"sslmode": "require"} (Postgres) or {"ssl": true}.',
    )


class ConnectionUpdate(BaseModel):
    """Only the fields sent change. Omit ``password`` to keep the stored one."""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    host: str | None = Field(default=None, min_length=1, max_length=255)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, min_length=1, max_length=255)
    username: str | None = Field(default=None, min_length=1, max_length=255)
    password: str | None = Field(default=None, min_length=1, max_length=1024)
    options: dict[str, Any] | None = None


class ConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    kind: ConnectionKind
    host: str
    port: int
    database: str
    username: str
    options: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class DatasetImport(BaseModel):
    connection_id: uuid.UUID
    name: str = Field(min_length=1, max_length=200)
    query: str = Field(min_length=1, max_length=50_000, description="One read-only SELECT.")

"""Workspace glossary and column description API models."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Synonym = Annotated[str, Field(min_length=1, max_length=120)]
ColumnNote = Annotated[str, Field(max_length=1000)]


class GlossaryTermCreate(BaseModel):
    term: str = Field(min_length=1, max_length=120, examples=["Loss ratio"])
    definition: str = Field(
        min_length=1,
        max_length=2000,
        examples=["Claims paid divided by earned premium for the same period."],
    )
    synonyms: list[Synonym] = Field(default_factory=list, max_length=10)


class GlossaryTermUpdate(BaseModel):
    """Only the fields sent change."""

    term: str | None = Field(default=None, min_length=1, max_length=120)
    definition: str | None = Field(default=None, min_length=1, max_length=2000)
    synonyms: list[Synonym] | None = Field(default=None, max_length=10)


class GlossaryTermRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    term: str
    definition: str
    synonyms: list[str]
    created_at: datetime
    updated_at: datetime


class ColumnNotesUpdate(BaseModel):
    """Replaces all of a dataset's column descriptions. A blank description removes one."""

    notes: dict[str, ColumnNote] = Field(max_length=500)

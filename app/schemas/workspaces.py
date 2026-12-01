"""Identity, workspace and membership API models."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.db.models import WorkspaceRole


class WorkspaceRead(BaseModel):
    id: uuid.UUID
    name: str
    role: WorkspaceRole
    created_at: datetime


class MeRead(BaseModel):
    id: uuid.UUID
    email: str | None
    name: str | None
    workspaces: list[WorkspaceRead]


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class MemberRead(BaseModel):
    user_id: uuid.UUID
    email: str | None
    name: str | None
    role: WorkspaceRole
    joined_at: datetime


class MemberCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    role: WorkspaceRole = WorkspaceRole.MEMBER


class MemberUpdate(BaseModel):
    role: WorkspaceRole

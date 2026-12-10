"""All ORM models, imported here so Alembic autogenerate sees the full metadata."""

from app.db.models.artifact import Artifact
from app.db.models.audit import AuditEvent
from app.db.models.checkpoint import TurnCheckpoint
from app.db.models.connection import ConnectionKind, DataConnection
from app.db.models.conversation import (
    Conversation,
    Message,
    MessageFeedback,
    MessageRole,
    conversation_datasets,
)
from app.db.models.dataset import Dataset, DatasetStatus
from app.db.models.glossary import GlossaryTerm
from app.db.models.job import Job, JobStatus
from app.db.models.saved_table import SavedTable, saved_table_sources
from app.db.models.user import User, WorkspaceMembership, WorkspaceRole
from app.db.models.workspace import Workspace

__all__ = [
    "Artifact",
    "AuditEvent",
    "ConnectionKind",
    "Conversation",
    "DataConnection",
    "Dataset",
    "DatasetStatus",
    "GlossaryTerm",
    "Job",
    "JobStatus",
    "Message",
    "MessageFeedback",
    "MessageRole",
    "SavedTable",
    "TurnCheckpoint",
    "User",
    "Workspace",
    "WorkspaceMembership",
    "WorkspaceRole",
    "conversation_datasets",
    "saved_table_sources",
]

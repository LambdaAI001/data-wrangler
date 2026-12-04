"""The workspace glossary: business terms and how this organisation defines them."""

import uuid

from sqlalchemy import ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, WorkspaceOwnedMixin


class GlossaryTerm(UUIDPrimaryKeyMixin, TimestampMixin, WorkspaceOwnedMixin, Base):
    """One defined term ("loss ratio", "active customer"). Bella applies the definition
    whenever a question uses the term or one of its synonyms."""

    __tablename__ = "glossary_terms"
    __table_args__ = (
        # One definition per term in a workspace, whatever its capitalisation.
        Index("uq_glossary_terms_workspace_term", "workspace_id", text("lower(term)"), unique=True),
    )

    term: Mapped[str] = mapped_column(String(120), nullable=False)
    definition: Mapped[str] = mapped_column(Text, nullable=False)
    synonyms: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    updated_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )

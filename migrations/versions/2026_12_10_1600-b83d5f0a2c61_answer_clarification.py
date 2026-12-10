"""answer clarification

Revision ID: b83d5f0a2c61
Revises: 7a4c2e91b0d3
Create Date: 2026-12-10 16:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b83d5f0a2c61"
down_revision: str | Sequence[str] | None = "7a4c2e91b0d3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("messages", sa.Column("clarification", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("messages", "clarification")

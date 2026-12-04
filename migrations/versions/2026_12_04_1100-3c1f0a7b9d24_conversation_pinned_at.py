"""conversation pinned_at

Revision ID: 3c1f0a7b9d24
Revises: efdd496c64d5
Create Date: 2026-12-04 11:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3c1f0a7b9d24"
down_revision: str | Sequence[str] | None = "efdd496c64d5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "conversations", sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("conversations", "pinned_at")

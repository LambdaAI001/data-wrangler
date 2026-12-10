"""answer cached prompt tokens

Revision ID: e5aad439be4e
Revises: 3c1f0a7b9d24
Create Date: 2026-12-10 09:00:00

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e5aad439be4e"
down_revision: str | Sequence[str] | None = "3c1f0a7b9d24"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("messages", sa.Column("cached_prompt_tokens", sa.Integer(), nullable=True))
    op.add_column("messages", sa.Column("cache_write_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("messages", "cache_write_tokens")
    op.drop_column("messages", "cached_prompt_tokens")

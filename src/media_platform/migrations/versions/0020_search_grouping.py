"""Separate read-only search grouping receipts from assistant navigation."""

import sqlalchemy as sa
from alembic import op

revision = "0020_search_grouping"
down_revision = "0019_playback_preparation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "assistant_turns",
        sa.Column("purpose", sa.String(24), nullable=False, server_default="navigation"),
    )


def downgrade() -> None:
    op.execute("DELETE FROM assistant_turns WHERE purpose = 'search_grouping'")
    op.drop_column("assistant_turns", "purpose")

"""Public multilingual discovery cache, separate from canonical identity."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0022_anime_discovery"
down_revision = "0021_anime_strategies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "anime_discovery",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("document", postgresql.JSONB(), nullable=False),
        sa.Column("search_text", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "discovery_cache",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("document", postgresql.JSONB(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_discovery_cache_expires_at", "discovery_cache", ["expires_at"])
    op.create_table(
        "anime_search_preferences",
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), primary_key=True),
        sa.Column("provider", sa.String(32), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM anime_search_preferences")):
        raise RuntimeError("Saved preferences must be preserved; restore a matching backup")
    op.drop_table("anime_search_preferences")
    op.drop_table("discovery_cache")
    op.drop_table("anime_discovery")

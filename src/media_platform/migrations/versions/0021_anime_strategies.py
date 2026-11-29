"""Persistent anime download strategies; existing library and watches are retained."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0021_anime_strategies"
down_revision = "0020_search_grouping"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "anime_strategies",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("owner_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("title_id", sa.UUID(), sa.ForeignKey("catalogue_titles.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("start_season", sa.Integer(), nullable=False),
        sa.Column("start_cour", sa.Integer(), nullable=False),
        sa.Column("start_episode", sa.Integer(), nullable=False),
        sa.Column("sources", postgresql.JSONB(), nullable=False),
        sa.Column("baseline", postgresql.JSONB(), nullable=False),
        sa.Column("episodes", postgresql.JSONB(), nullable=False),
        sa.Column("skipped", postgresql.JSONB(), nullable=False),
        sa.Column("requested", postgresql.JSONB(), nullable=False),
        sa.Column(
            "next_check_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("error_code", sa.String(64)),
        sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id")),
        sa.UniqueConstraint("profile_id", "title_id", name="uq_anime_strategy_title"),
        sa.CheckConstraint(
            "mode IN ('full','from','watch','single')", name="ck_anime_strategy_mode"
        ),
    )

    op.create_table(
        "anime_release_reviews",
        sa.Column(
            "candidate_id", sa.UUID(), sa.ForeignKey("release_candidates.id"), primary_key=True
        ),
        sa.Column("strategy_id", sa.UUID(), sa.ForeignKey("anime_strategies.id"), nullable=False),
        sa.Column("candidate_fingerprint", sa.String(64), nullable=False),
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM anime_strategies")):
        raise RuntimeError("Anime strategies must be preserved; restore a matching backup instead")
    op.drop_table("anime_release_reviews")
    op.drop_table("anime_strategies")

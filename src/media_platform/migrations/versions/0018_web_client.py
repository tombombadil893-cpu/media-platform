"""Retained viewing state and revocable browser playback."""

import sqlalchemy as sa
from alembic import op

revision = "0018_web_client"
down_revision = "0017_transfer_notices"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "title_preferences",
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), primary_key=True),
        sa.Column("title_id", sa.UUID(), sa.ForeignKey("catalogue_titles.id"), primary_key=True),
        sa.Column("saved", sa.Boolean(), nullable=False),
        sa.Column("watched", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "viewing_progress",
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), primary_key=True),
        sa.Column(
            "episode_id", sa.UUID(), sa.ForeignKey("catalogue_episodes.id"), primary_key=True
        ),
        sa.Column("position_ms", sa.BigInteger(), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("active_session_id", sa.UUID()),
        sa.CheckConstraint(
            "position_ms >= 0 AND duration_ms > 0 AND version > 0", name="ck_viewing_progress"
        ),
    )
    op.create_table(
        "playback_sessions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("auth_session_id", sa.UUID(), sa.ForeignKey("auth_sessions.id"), nullable=False),
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("episode_id", sa.UUID(), sa.ForeignKey("catalogue_episodes.id"), nullable=False),
        sa.Column("transfer_id", sa.UUID(), sa.ForeignKey("transfers.id"), nullable=False),
        sa.Column("device_name", sa.String(80), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("duration_ms", sa.BigInteger(), nullable=False),
        sa.Column("position_ms", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_playback_sessions_user_id", "playback_sessions", ["user_id"])


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT (SELECT count(*) FROM viewing_progress) + (SELECT count(*) FROM title_preferences) + (SELECT count(*) FROM playback_sessions)"
        )
        .scalar()
    ):
        raise RuntimeError("Viewing history exists; restore a compatible backup instead")
    op.drop_table("playback_sessions")
    op.drop_table("viewing_progress")
    op.drop_table("title_preferences")

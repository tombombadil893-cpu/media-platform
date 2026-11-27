"""Bind revocable players to durable private playback preparation jobs."""

import sqlalchemy as sa
from alembic import op

revision = "0019_playback_preparation"
down_revision = "0018_web_client"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("playback_sessions", sa.Column("preparation_job_id", sa.UUID()))
    op.create_foreign_key(
        "fk_playback_preparation", "playback_sessions", "jobs", ["preparation_job_id"], ["id"]
    )
    op.create_index(
        "ix_playback_sessions_preparation_job_id", "playback_sessions", ["preparation_job_id"]
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM playback_sessions WHERE preparation_job_id IS NOT NULL"
        )
        .scalar()
    ):
        raise RuntimeError("Prepared playback exists; restore a compatible backup instead")
    op.drop_index("ix_playback_sessions_preparation_job_id", "playback_sessions")
    op.drop_constraint("fk_playback_preparation", "playback_sessions", type_="foreignkey")
    op.drop_column("playback_sessions", "preparation_job_id")

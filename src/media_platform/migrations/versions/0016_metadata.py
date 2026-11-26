"""Reviewed metadata import receipts and current source schedules."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016_metadata"
down_revision = "0015_chat_preferences"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "metadata_snapshots",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("actor_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.UUID(), sa.ForeignKey("auth_sessions.id"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
        sa.Column("record_id", sa.UUID(), sa.ForeignKey("source_records.id")),
    )
    op.create_table(
        "metadata_documents",
        sa.Column("record_id", sa.UUID(), sa.ForeignKey("source_records.id"), primary_key=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("document", JSONB(), nullable=False),
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT (SELECT count(*) FROM metadata_snapshots) + (SELECT count(*) FROM metadata_documents)"
        )
        .scalar()
    ):
        raise RuntimeError("Metadata history exists; restore a compatible backup instead")
    op.drop_table("metadata_documents")
    op.drop_table("metadata_snapshots")

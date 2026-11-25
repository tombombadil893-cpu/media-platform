"""Persistent library health and scan receipts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009_operations"
down_revision = "0008_dub_upgrades"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "library_assets",
        sa.Column("integrity_state", sa.String(16), server_default="unchecked", nullable=False),
    )
    op.add_column(
        "library_assets", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "library_scans",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("job_id", sa.UUID(), sa.ForeignKey("jobs.id")),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("summary", postgresql.JSONB(), nullable=False),
        sa.Column("error_code", sa.String(80)),
    )


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT count(*) FROM library_scans").scalar():
        raise RuntimeError("Library scan history exists; restore a compatible backup instead")
    op.drop_table("library_scans")
    op.drop_column("library_assets", "checked_at")
    op.drop_column("library_assets", "integrity_state")

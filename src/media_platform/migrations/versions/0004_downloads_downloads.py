"""downloads"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004_downloads"
down_revision = "0003_planning"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "storage_roots",
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("path", sa.Text(), nullable=False),
        sa.Column("filesystem_id", sa.String(length=32), nullable=False),
        sa.Column("inode", sa.BigInteger(), nullable=False),
        sa.Column("marker", sa.String(length=36), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kind"),
        sa.UniqueConstraint("path"),
    )
    op.create_table(
        "library_assets",
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("root_id", sa.UUID(), nullable=False),
        sa.Column("relative_name", sa.String(length=80), nullable=False),
        sa.Column("media_report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["root_id"],
            ["storage_roots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("relative_name"),
        sa.UniqueConstraint("sha256"),
    )
    op.create_table(
        "http_resources",
        sa.Column("candidate_id", sa.UUID(), nullable=False),
        sa.Column("candidate_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("staging_root_id", sa.UUID(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("secret_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["release_candidates.id"],
        ),
        sa.ForeignKeyConstraint(
            ["staging_root_id"],
            ["storage_roots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "transfers",
        sa.Column("plan_id", sa.UUID(), nullable=False),
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("resource_id", sa.UUID(), nullable=False),
        sa.Column("staging_root_id", sa.UUID(), nullable=False),
        sa.Column("library_root_id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=True),
        sa.Column("asset_id", sa.UUID(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("container", sa.String(length=8), nullable=False),
        sa.Column("reservation_bytes", sa.BigInteger(), nullable=False),
        sa.Column("bytes_downloaded", sa.BigInteger(), nullable=False),
        sa.Column("bytes_per_second", sa.BigInteger(), nullable=False),
        sa.Column("etag", sa.String(length=512), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('queued','downloading','verifying','importing','paused','cancelled','failed','completed')",
            name="ck_transfer_state",
        ),
        sa.CheckConstraint(
            "bytes_downloaded >= 0 AND bytes_downloaded <= size_bytes AND reservation_bytes >= 0",
            name="ck_transfer_bytes",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"],
            ["library_assets.id"],
        ),
        sa.ForeignKeyConstraint(
            ["job_id"],
            ["jobs.id"],
        ),
        sa.ForeignKeyConstraint(
            ["library_root_id"],
            ["storage_roots.id"],
        ),
        sa.ForeignKeyConstraint(
            ["plan_id"],
            ["download_plans.id"],
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
        ),
        sa.ForeignKeyConstraint(
            ["resource_id"],
            ["http_resources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["staging_root_id"],
            ["storage_roots.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("plan_id"),
    )
    op.create_index(op.f("ix_transfers_profile_id"), "transfers", ["profile_id"], unique=False)
    op.create_table(
        "import_journals",
        sa.Column("transfer_id", sa.UUID(), nullable=False),
        sa.Column("phase", sa.String(length=16), nullable=False),
        sa.Column("relative_name", sa.String(length=80), nullable=False),
        sa.Column("media_report", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["transfer_id"],
            ["transfers.id"],
        ),
        sa.PrimaryKeyConstraint("transfer_id"),
    )


def downgrade():
    op.drop_table("import_journals")
    op.drop_index(op.f("ix_transfers_profile_id"), table_name="transfers")
    op.drop_table("transfers")
    op.drop_table("http_resources")
    op.drop_table("library_assets")
    op.drop_table("storage_roots")

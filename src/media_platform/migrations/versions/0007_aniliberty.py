"""Explicit provider adapters and torrent-derived content hashes."""

import sqlalchemy as sa
from alembic import op

revision = "0007_aniliberty"
down_revision = "0006_torrents_batches"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "provider_feeds",
        sa.Column("adapter", sa.String(32), nullable=False, server_default="manifest_v1"),
    )
    op.alter_column("transfers", "sha256", existing_type=sa.String(64), nullable=True)
    op.create_check_constraint(
        "ck_transfer_hash_required",
        "transfers",
        "sha256 IS NOT NULL OR (protocol = 'torrent' AND state IN ('queued','downloading','paused','cancelled','failed'))",
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT (SELECT count(*) FROM provider_feeds WHERE adapter <> 'manifest_v1') + (SELECT count(*) FROM transfers WHERE sha256 IS NULL)"
        )
        .scalar()
    ):
        raise RuntimeError("Provider/probing state exists; restore a compatible backup instead")
    op.drop_constraint("ck_transfer_hash_required", "transfers", type_="check")
    op.alter_column("transfers", "sha256", existing_type=sa.String(64), nullable=False)
    op.drop_column("provider_feeds", "adapter")

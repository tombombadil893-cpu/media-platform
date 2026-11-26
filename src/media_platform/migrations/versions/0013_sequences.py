"""Persist reviewed episode order; existing batch receipts retain their old policy."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013_sequences"
down_revision = "0012_chat_actions"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "download_batches",
        sa.Column("sequential", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column(
        "download_batches",
        sa.Column("sequence_suspended", sa.Boolean(), server_default=sa.false(), nullable=False),
    )
    op.add_column("batch_items", sa.Column("position", sa.Integer(), nullable=True))
    op.add_column(
        "batch_items", sa.Column("order_key", postgresql.ARRAY(sa.Integer()), nullable=True)
    )
    op.add_column("batch_items", sa.Column("order_label", sa.String(400), nullable=True))
    op.add_column(
        "batch_items", sa.Column("skipped", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.create_unique_constraint("uq_batch_position", "batch_items", ["batch_id", "position"])
    op.create_check_constraint(
        "ck_batch_position", "batch_items", "position IS NULL OR position > 0"
    )
    op.create_index("ix_batch_items_transfer", "batch_items", ["transfer_id"])


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql("SELECT count(*) FROM download_batches WHERE sequential")
        .scalar()
    ):
        raise RuntimeError(
            "Sequential download history exists; restore a compatible backup instead"
        )
    op.drop_index("ix_batch_items_transfer", table_name="batch_items")
    op.drop_constraint("ck_batch_position", "batch_items", type_="check")
    op.drop_constraint("uq_batch_position", "batch_items", type_="unique")
    for name in ("skipped", "order_label", "order_key", "position"):
        op.drop_column("batch_items", name)
    op.drop_column("download_batches", "sequence_suspended")
    op.drop_column("download_batches", "sequential")

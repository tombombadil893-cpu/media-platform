"""Completion/failure inbox events also cover manually requested downloads."""

import sqlalchemy as sa
from alembic import op

revision = "0017_transfer_notices"
down_revision = "0016_metadata"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("notifications", "watch_id", nullable=True)
    op.create_table(
        "transfer_notices",
        sa.Column("transfer_id", sa.UUID(), sa.ForeignKey("transfers.id"), primary_key=True),
        sa.Column("version", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(40), primary_key=True),
        sa.Column("notification_id", sa.UUID(), sa.ForeignKey("notifications.id")),
    )
    # A software upgrade does not replay old completions as new events.
    op.execute(
        "INSERT INTO transfer_notices (transfer_id, version, kind) SELECT id, version, 'download_' || state FROM transfers WHERE state IN ('completed', 'failed')"
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT (SELECT count(*) FROM transfer_notices) + (SELECT count(*) FROM notifications WHERE watch_id IS NULL)"
        )
        .scalar()
    ):
        raise RuntimeError(
            "Download notification history exists; restore a compatible backup instead"
        )
    op.drop_table("transfer_notices")
    op.alter_column("notifications", "watch_id", nullable=False)

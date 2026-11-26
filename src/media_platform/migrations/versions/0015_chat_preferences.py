"""Per-connection notification preference, separate from profile watch grants."""

import sqlalchemy as sa
from alembic import op

revision = "0015_chat_preferences"
down_revision = "0014_guided_chat"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "telegram_bindings",
        sa.Column("notice_mode", sa.String(16), nullable=False, server_default="all"),
    )
    op.add_column(
        "telegram_bindings",
        sa.Column("preference_version", sa.Integer(), nullable=False, server_default="1"),
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM telegram_bindings WHERE notice_mode <> 'all' OR preference_version <> 1"
        )
        .scalar()
    ):
        raise RuntimeError(
            "Saved notification preferences exist; restore a compatible backup instead"
        )
    op.drop_column("telegram_bindings", "preference_version")
    op.drop_column("telegram_bindings", "notice_mode")

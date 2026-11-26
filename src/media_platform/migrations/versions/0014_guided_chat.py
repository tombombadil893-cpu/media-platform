"""Private binding-scoped guided menus and outgoing inline keyboards."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0014_guided_chat"
down_revision = "0013_sequences"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("telegram_events", sa.Column("markup", postgresql.JSONB(), nullable=True))
    op.create_table(
        "chat_menus",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "event_id", sa.UUID(), sa.ForeignKey("telegram_events.id"), unique=True, nullable=False
        ),
        sa.Column("binding_id", sa.UUID(), sa.ForeignKey("telegram_bindings.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("options", postgresql.JSONB(), nullable=False),
        sa.Column("results", postgresql.JSONB(), nullable=False),
    )


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT count(*) FROM chat_menus").scalar():
        raise RuntimeError("Guided chat history exists; restore a compatible backup instead")
    op.drop_table("chat_menus")
    op.drop_column("telegram_events", "markup")

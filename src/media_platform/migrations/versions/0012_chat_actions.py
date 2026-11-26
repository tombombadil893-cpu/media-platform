"""Durable review/confirmation receipts for chat controls."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0012_chat_actions"
down_revision = "0011_assistant"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "chat_actions",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "event_id", sa.UUID(), sa.ForeignKey("telegram_events.id"), nullable=False, unique=True
        ),
        sa.Column("binding_id", sa.UUID(), sa.ForeignKey("telegram_bindings.id"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("snapshot_hash", sa.String(64), nullable=False),
        sa.Column("token_hash", sa.String(64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("result", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending','executed','invalidated')", name="ck_chat_action_state"
        ),
    )


def downgrade():
    if op.get_bind().exec_driver_sql("SELECT count(*) FROM chat_actions").scalar():
        raise RuntimeError("Chat action history exists; restore a compatible backup instead")
    op.drop_table("chat_actions")

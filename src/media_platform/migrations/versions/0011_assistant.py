"""Optional assistant receipts and restore quarantine."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0011_assistant"
down_revision = "0010_telegram"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "assistant_control",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("suspended", sa.Boolean(), nullable=False),
        sa.Column(
            "next_allowed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name="ck_assistant_singleton"),
    )
    op.create_table(
        "assistant_turns",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("profile_id", sa.UUID(), sa.ForeignKey("profiles.id"), nullable=False),
        sa.Column("actor_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.UUID(), sa.ForeignKey("auth_sessions.id"), nullable=False),
        sa.Column("episode_id", sa.UUID(), sa.ForeignKey("catalogue_episodes.id"), nullable=True),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_fingerprint", sa.String(64), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("proposal", postgresql.JSONB(), nullable=False),
        sa.Column("error_code", sa.String(64), nullable=True),
        sa.UniqueConstraint(
            "profile_id", "actor_id", "idempotency_key", name="uq_assistant_request"
        ),
        sa.CheckConstraint(
            "state IN ('requesting','proposed','failed','uncertain','invalidated')",
            name="ck_assistant_state",
        ),
    )
    op.create_index("ix_assistant_actor_created", "assistant_turns", ["actor_id", "created_at"])


def downgrade():
    for table in ("assistant_turns", "assistant_control"):
        if op.get_bind().exec_driver_sql("SELECT count(*) FROM " + table).scalar():
            raise RuntimeError("Assistant history exists; restore a compatible backup instead")
    op.drop_index("ix_assistant_actor_created", table_name="assistant_turns")
    op.drop_table("assistant_turns")
    op.drop_table("assistant_control")

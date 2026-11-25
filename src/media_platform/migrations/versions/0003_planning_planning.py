"""planning"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0003_planning"
down_revision = "0002_catalogue"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "acquisition_sources",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("allow_http", sa.Boolean(), nullable=False),
        sa.Column("allow_torrent", sa.Boolean(), nullable=False),
        sa.Column("requires_seeding", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.PrimaryKeyConstraint("provider"),
    )
    op.create_table(
        "dub_groups",
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("normalized", sa.String(length=600), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("normalized"),
    )
    op.create_table(
        "dub_aliases",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("normalized", sa.String(length=600), nullable=False),
        sa.Column("label", sa.String(length=300), nullable=False),
        sa.Column("group_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["dub_groups.id"],
        ),
        sa.PrimaryKeyConstraint("provider", "normalized"),
    )
    op.create_table(
        "profile_policies",
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("scope", sa.String(length=64), nullable=False),
        sa.Column("title_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("rules", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
        ),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("profile_id", "scope"),
    )
    op.create_table(
        "release_candidates",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("source_episode_id", sa.String(length=128), nullable=False),
        sa.Column("release_id", sa.String(length=128), nullable=False),
        sa.Column("episode_id", sa.UUID(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("binding", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["catalogue_episodes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["source_records.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "record_id", "source_episode_id", "release_id", name="uq_release_candidate"
        ),
    )
    op.create_index(
        op.f("ix_release_candidates_episode_id"), "release_candidates", ["episode_id"], unique=False
    )
    op.create_index(
        op.f("ix_release_candidates_record_id"), "release_candidates", ["record_id"], unique=False
    )
    op.create_table(
        "download_plans",
        sa.Column("profile_id", sa.UUID(), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=False),
        sa.Column("episode_id", sa.UUID(), nullable=False),
        sa.Column("candidate_id", sa.UUID(), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("request_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=True),
        sa.Column("token_session_id", sa.UUID(), nullable=True),
        sa.ForeignKeyConstraint(["token_session_id"], ["auth_sessions.id"]),
        sa.Column("token_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("mode IN ('manual','automatic','assisted')", name="ck_plan_mode"),
        sa.CheckConstraint(
            "state IN ('proposed','authorized','blocked','cancelled','expired','stale')",
            name="ck_plan_state",
        ),
        sa.CheckConstraint(
            "state NOT IN ('proposed','authorized') OR candidate_id IS NOT NULL",
            name="ck_plan_candidate",
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["release_candidates.id"],
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["catalogue_episodes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["profile_id"],
            ["profiles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "profile_id", "actor_id", "idempotency_key", name="uq_plan_idempotency"
        ),
    )
    op.create_index(
        op.f("ix_download_plans_profile_id"), "download_plans", ["profile_id"], unique=False
    )


def downgrade():
    op.drop_index(op.f("ix_download_plans_profile_id"), table_name="download_plans")
    op.drop_table("download_plans")
    op.drop_index(op.f("ix_release_candidates_record_id"), table_name="release_candidates")
    op.drop_index(op.f("ix_release_candidates_episode_id"), table_name="release_candidates")
    op.drop_table("release_candidates")
    op.drop_table("profile_policies")
    op.drop_table("dub_aliases")
    op.drop_table("dub_groups")
    op.drop_table("acquisition_sources")

"""catalogue"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002_catalogue"
down_revision = "0001_foundation"
branch_labels = None
depends_on = None


def upgrade():
    # Trusted PostgreSQL extension; the application owns only its own database.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.create_table(
        "catalogue_titles",
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("normalized", sa.String(length=600), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("format", sa.String(length=16), nullable=False),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "format IN ('series','movie','ova','ona','special')", name="ck_title_format"
        ),
        sa.CheckConstraint("kind IN ('anime','movie','tv')", name="ck_title_kind"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_catalogue_titles_normalized"), "catalogue_titles", ["normalized"], unique=False
    )
    op.create_table(
        "source_records",
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("source_id", sa.String(length=128), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("identity_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("provider", "source_id", name="uq_source_record"),
    )
    op.create_table(
        "catalogue_parts",
        sa.Column("title_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("season", sa.Integer(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=300), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('season','cour','movie','ova','ona','special')", name="ck_part_kind"
        ),
        sa.CheckConstraint("season >= 0 AND number > 0", name="ck_part_number"),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("id", "title_id", name="uq_part_title"),
        sa.UniqueConstraint("title_id", "kind", "season", "number", name="uq_catalogue_part"),
    )
    op.create_index(
        op.f("ix_catalogue_parts_title_id"), "catalogue_parts", ["title_id"], unique=False
    )
    op.create_table(
        "source_observations",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["source_records.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id", "revision", name="uq_source_observation"),
    )
    op.create_index(
        op.f("ix_source_observations_record_id"), "source_observations", ["record_id"], unique=False
    )
    op.create_table(
        "synopsis_candidates",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("fingerprint", sa.String(length=64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("attribution", sa.String(length=500), nullable=False),
        sa.Column("last_revision", sa.Integer(), nullable=False),
        sa.Column("review", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reviewed_by", sa.UUID(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "review IN ('pending','verified_english','rejected')", name="ck_synopsis_review"
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["source_records.id"],
        ),
        sa.ForeignKeyConstraint(["reviewed_by"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("record_id", "fingerprint", name="uq_synopsis_content"),
    )
    op.create_index(
        op.f("ix_synopsis_candidates_record_id"), "synopsis_candidates", ["record_id"], unique=False
    )
    op.create_table(
        "title_aliases",
        sa.Column("title_id", sa.UUID(), nullable=False),
        sa.Column("text", sa.String(length=300), nullable=False),
        sa.Column("normalized", sa.String(length=600), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("title_id", "normalized", "language", name="uq_title_alias"),
    )
    op.create_index(
        "ix_alias_trigram",
        "title_aliases",
        ["normalized"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.create_index(
        op.f("ix_title_aliases_normalized"), "title_aliases", ["normalized"], unique=False
    )
    op.create_index(op.f("ix_title_aliases_title_id"), "title_aliases", ["title_id"], unique=False)
    op.create_table(
        "catalogue_episodes",
        sa.Column("title_id", sa.UUID(), nullable=False),
        sa.Column("part_id", sa.UUID(), nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("absolute_number", sa.Integer(), nullable=True),
        sa.Column("name", sa.String(length=300), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "number > 0 AND (absolute_number IS NULL OR absolute_number > 0)",
            name="ck_episode_number",
        ),
        sa.ForeignKeyConstraint(
            ["part_id", "title_id"],
            ["catalogue_parts.id", "catalogue_parts.title_id"],
        ),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("part_id", "number", name="uq_episode_part_number"),
        sa.UniqueConstraint("title_id", "absolute_number", name="uq_episode_absolute"),
    )
    op.create_index(
        op.f("ix_catalogue_episodes_part_id"), "catalogue_episodes", ["part_id"], unique=False
    )
    op.create_index(
        op.f("ix_catalogue_episodes_title_id"), "catalogue_episodes", ["title_id"], unique=False
    )
    op.create_table(
        "external_identities",
        sa.Column("namespace", sa.String(length=64), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("title_id", sa.UUID(), nullable=False),
        sa.Column("part_id", sa.UUID(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["part_id", "title_id"],
            ["catalogue_parts.id", "catalogue_parts.title_id"],
        ),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("namespace", "external_id", name="uq_external_identity"),
    )
    op.create_index(
        op.f("ix_external_identities_title_id"), "external_identities", ["title_id"], unique=False
    )
    op.create_table(
        "title_mappings",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("title_id", sa.UUID(), nullable=True),
        sa.Column("part_id", sa.UUID(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("identity_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("observation_revision", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("actor_id", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "(state = 'confirmed' AND title_id IS NOT NULL) OR (state = 'rejected' AND title_id IS NULL AND part_id IS NULL)",
            name="ck_title_mapping_state",
        ),
        sa.ForeignKeyConstraint(["actor_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["part_id", "title_id"],
            ["catalogue_parts.id", "catalogue_parts.title_id"],
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["source_records.id"],
        ),
        sa.ForeignKeyConstraint(
            ["title_id"],
            ["catalogue_titles.id"],
        ),
        sa.PrimaryKeyConstraint("record_id"),
    )
    op.create_index(
        op.f("ix_title_mappings_title_id"), "title_mappings", ["title_id"], unique=False
    )
    op.create_table(
        "episode_mappings",
        sa.Column("record_id", sa.UUID(), nullable=False),
        sa.Column("source_episode_id", sa.String(length=128), nullable=False),
        sa.Column("episode_id", sa.UUID(), nullable=False),
        sa.Column("mapping_version", sa.Integer(), nullable=False),
        sa.Column("episode_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.ForeignKeyConstraint(
            ["episode_id"],
            ["catalogue_episodes.id"],
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["source_records.id"],
        ),
        sa.PrimaryKeyConstraint("record_id", "source_episode_id"),
    )


def downgrade():
    # Retain pg_trgm: it may predate this application or be used by other schemas.
    op.drop_table("episode_mappings")
    op.drop_index(op.f("ix_title_mappings_title_id"), table_name="title_mappings")
    op.drop_table("title_mappings")
    op.drop_index(op.f("ix_external_identities_title_id"), table_name="external_identities")
    op.drop_table("external_identities")
    op.drop_index(op.f("ix_catalogue_episodes_title_id"), table_name="catalogue_episodes")
    op.drop_index(op.f("ix_catalogue_episodes_part_id"), table_name="catalogue_episodes")
    op.drop_table("catalogue_episodes")
    op.drop_index(op.f("ix_title_aliases_title_id"), table_name="title_aliases")
    op.drop_index(op.f("ix_title_aliases_normalized"), table_name="title_aliases")
    op.drop_index(
        "ix_alias_trigram",
        table_name="title_aliases",
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.drop_table("title_aliases")
    op.drop_index(op.f("ix_synopsis_candidates_record_id"), table_name="synopsis_candidates")
    op.drop_table("synopsis_candidates")
    op.drop_index(op.f("ix_source_observations_record_id"), table_name="source_observations")
    op.drop_table("source_observations")
    op.drop_index(op.f("ix_catalogue_parts_title_id"), table_name="catalogue_parts")
    op.drop_table("catalogue_parts")
    op.drop_table("source_records")
    op.drop_index(op.f("ix_catalogue_titles_normalized"), table_name="catalogue_titles")
    op.drop_table("catalogue_titles")

"""First locally observed availability anchors DUB fallback waits."""

import sqlalchemy as sa
from alembic import op

revision = "0008_dub_upgrades"
down_revision = "0007_aniliberty"
branch_labels = depends_on = None


def upgrade():
    op.add_column(
        "release_candidates",
        sa.Column("first_available_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Conservatively start existing available candidates' waits at migration time.
    op.execute(
        "UPDATE release_candidates SET first_available_at = clock_timestamp() WHERE payload->>'availability' = 'available'"
    )


def downgrade():
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT count(*) FROM profile_policies WHERE rules->>'audio_mode' IN ('upgrade_later','custom_priority') OR coalesce((rules->>'download_priority')::int,0) <> 0"
        )
        .scalar()
    ):
        raise RuntimeError("DUB upgrade policies exist; restore a compatible backup instead")
    op.drop_column("release_candidates", "first_available_at")

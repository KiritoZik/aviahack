"""Persist the carrier replay lifecycle and its resource revision."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "carrier_workspace",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("resource_revision", sa.Integer, nullable=False),
    )
    op.create_table(
        "carrier_replay_record",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("stage", sa.String(24), nullable=False),
        sa.Column("parent_id", sa.String(80), sa.ForeignKey("carrier_replay_record.id")),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("known_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("payload", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
    )
    op.create_index("ix_carrier_replay_stage_parent", "carrier_replay_record", ["stage", "parent_id"])
    op.create_index("ix_carrier_replay_stage_known", "carrier_replay_record", ["stage", "known_at", "created_at"])


def downgrade():
    op.drop_index("ix_carrier_replay_stage_known", table_name="carrier_replay_record")
    op.drop_index("ix_carrier_replay_stage_parent", table_name="carrier_replay_record")
    op.drop_table("carrier_replay_record")
    op.drop_table("carrier_workspace")

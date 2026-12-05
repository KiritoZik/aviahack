"""Record factual dispatcher decisions against immutable pilot comparisons."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    document = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "pilot_decision_log",
        sa.Column("actor", sa.String(120), primary_key=True),
        sa.Column("client_id", sa.String(36), primary_key=True),
        sa.Column("scenario_id", sa.Text, nullable=False),
        sa.Column("revision", sa.String(64), nullable=False),
        sa.Column("snapshot_id", sa.Text, nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("point", sa.String(120), nullable=False),
        sa.Column("cargo", sa.String(120), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("recommendation_choice", sa.String(32)),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("comparison", document, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["scenario_id", "revision"],
            ["monitoring_release_revision.scenario_id", "monitoring_release_revision.digest"],
        ),
    )
    op.create_index(
        "ix_pilot_decision_slice",
        "pilot_decision_log",
        ["actor", "scenario_id", "revision", "as_of", "point", "cargo", "created_at"],
    )


def downgrade():
    op.drop_index("ix_pilot_decision_slice", table_name="pilot_decision_log")
    op.drop_table("pilot_decision_log")

"""Store the dispatcher's choice for a scenario lot and cutoff."""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "dispatcher_decision",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column(
            "scenario_id", sa.Text, sa.ForeignKey("decision_bundle.id"), nullable=False
        ),
        sa.Column("snapshot_id", sa.Text, nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lot", sa.Text, nullable=False),
        sa.Column("point", sa.Text, nullable=False),
        sa.Column("cargo", sa.Text, nullable=False),
        sa.Column("path_id", sa.Text, nullable=False),
        sa.Column("strategy", sa.Text, nullable=False),
        sa.Column("deadline_kg", sa.BigInteger, nullable=False),
        sa.Column("total_cost_rub", sa.BigInteger, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "scenario_id", "as_of", "lot", name="uq_dispatcher_decision_slice_lot"
        ),
    )


def downgrade():
    op.drop_table("dispatcher_decision")

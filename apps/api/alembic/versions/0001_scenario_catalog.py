"""Create the scenario catalog."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "scenario_catalog",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("origin_class", sa.Text(), nullable=False),
        sa.Column("reference_cutoffs", JSONB(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("scenario_catalog")

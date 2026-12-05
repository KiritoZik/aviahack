"""Publish imported plan versions to the read-only monitoring API."""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "monitoring_release",
        sa.Column("id", sa.Text(), sa.ForeignKey("decision_bundle.id"), primary_key=True),
    )


def downgrade():
    op.drop_table("monitoring_release")

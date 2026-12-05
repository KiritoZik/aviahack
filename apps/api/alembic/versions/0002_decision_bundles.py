"""Store immutable inputs and separate evaluation evidence."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("decision_bundle", "evaluation_evidence"):
        op.create_table(
            table,
            sa.Column(
                "id", sa.Text, sa.ForeignKey("scenario_catalog.id"), primary_key=True
            ),
            sa.Column("payload", JSONB, nullable=False),
        )


def downgrade():
    op.drop_table("evaluation_evidence")
    op.drop_table("decision_bundle")

"""Keep immutable monitoring revisions and an atomic activation pointer."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    document = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "monitoring_release_revision",
        sa.Column(
            "scenario_id",
            sa.Text,
            sa.ForeignKey("scenario_catalog.id"),
            primary_key=True,
        ),
        sa.Column("digest", sa.Text, primary_key=True),
        sa.Column("scenario", document, nullable=False),
        sa.Column("bundle", document, nullable=False),
        sa.Column("outcomes", document, nullable=False),
    )
    op.create_table(
        "monitoring_release_active",
        sa.Column("scenario_id", sa.Text, primary_key=True),
        sa.Column("digest", sa.Text, nullable=False),
        sa.ForeignKeyConstraint(
            ["scenario_id", "digest"],
            [
                "monitoring_release_revision.scenario_id",
                "monitoring_release_revision.digest",
            ],
        ),
    )


def downgrade():
    op.drop_table("monitoring_release_active")
    op.drop_table("monitoring_release_revision")

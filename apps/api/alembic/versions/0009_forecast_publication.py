"""Track prepared regional forecast releases published to the local dispatcher."""
from alembic import op
import sqlalchemy as sa

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("forecast_publication",
                    sa.Column("key", sa.Text, primary_key=True),
                    sa.Column("digest", sa.Text, nullable=False))


def downgrade():
    op.drop_table("forecast_publication")

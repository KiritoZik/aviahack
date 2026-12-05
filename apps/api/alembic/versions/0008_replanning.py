"""Preserve stored decisions, their occupied intervals and the durable calculation queue."""
from datetime import datetime

from hashlib import sha256
import json

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("carrier_planning_job",
        sa.Column("id", sa.String(80), primary_key=True),
        sa.Column("snapshot_id", sa.String(80), sa.ForeignKey("carrier_replay_record.id"), nullable=False, unique=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("actor", sa.String(120), nullable=False),
        sa.Column("lease_token", sa.String(36)), sa.Column("lease_until", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False), sa.Column("error", sa.String))
    holds = op.create_table("carrier_reservation",
        sa.Column("decision_id", sa.String(80), sa.ForeignKey("carrier_replay_record.id"), primary_key=True),
        sa.Column("resource_id", sa.String, primary_key=True),
        sa.Column("start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("end", sa.DateTime(timezone=True), nullable=False))
    op.create_index("ix_carrier_resource_period", holds.name, ["resource_id", "start", "end"])
    connection = op.get_bind()
    records = sa.Table("carrier_replay_record", sa.MetaData(), autoload_with=connection)
    for decision in connection.scalars(sa.select(records.c.payload).where(records.c.stage == "decision")):
        for move in decision["plan"]["moves"]:
            connection.execute(holds.insert().values(
                decision_id=decision["id"], resource_id=move["resource_id"],
                start=datetime.fromisoformat(move["latest_start"]), end=datetime.fromisoformat(move["acceptance_at"])))
    history = op.create_table("evaluation_revision",
        sa.Column("scenario_id", sa.Text, sa.ForeignKey("scenario_catalog.id"), primary_key=True),
        sa.Column("digest", sa.Text, primary_key=True), sa.Column("payload", sa.JSON, nullable=False))
    op.add_column("evaluation_evidence", sa.Column("revision", sa.Text))
    meta = sa.MetaData()
    releases = sa.Table("monitoring_release_revision", meta, autoload_with=connection)
    active = sa.Table("evaluation_evidence", meta, autoload_with=connection)
    seen = set()

    def archive(scenario, payload):
        canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
        digest = sha256(canonical).hexdigest()
        if (scenario, digest) not in seen:
            connection.execute(history.insert().values(scenario_id=scenario, digest=digest, payload=payload))
            seen.add((scenario, digest))
        return digest

    for scenario, payload in connection.execute(sa.select(releases.c.scenario_id, releases.c.outcomes)):
        archive(scenario, payload)
    for scenario, payload in connection.execute(sa.select(active.c.id, active.c.payload)):
        connection.execute(active.update().where(active.c.id == scenario).values(revision=archive(scenario, payload)))


def downgrade():
    op.drop_column("evaluation_evidence", "revision")
    op.drop_table("evaluation_revision")
    op.drop_table("carrier_reservation")
    op.drop_table("carrier_planning_job")

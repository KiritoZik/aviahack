"""Run inside the isolated database created by scripts/check-upgrade.sh."""
import gzip
import json
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from arcticflow.api.carrier import ReplayDecision, Run, public_snapshot
from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.catalog import active_revisions, revisions, scenarios
from arcticflow.monitoring.release_view import release_view
from arcticflow.monitoring.reproduce import reproduce

history = json.loads(gzip.decompress(Path("/tmp/history.json.gz").read_bytes()))
config = Config("alembic.ini")
command.upgrade(config, "0007")
with engine.begin() as conn:
    conn.execute(scenarios.insert(), history["scenario"])
    conn.execute(revisions.insert(), history["release"])
    rel = history["release"]
    conn.execute(active_revisions.insert(), {"scenario_id": rel["scenario_id"], "digest": rel["digest"]})
    for row in history["records"]:
        for key in ("known_at", "created_at"):
            if row[key] is not None:
                row[key] = datetime.fromisoformat(row[key])
        conn.execute(ledger.records.insert(), row)

command.upgrade(config, "head")
with engine.connect() as conn:
    original = {r["stage"]: r["payload"] for r in history["records"]}
    for kind, record in original.items():
        assert ledger.read_record(conn, kind, record["id"]) == record
    snapshot = public_snapshot(original["snapshot"])
    run = Run.model_validate(original["run"])
    decision = ReplayDecision.model_validate(original["decision"])
    assert decision.planning_run_id == run.id and run.snapshot_id == snapshot.id
    view, digest, pinned = release_view(conn, snapshot.scenario_id, snapshot.as_of, snapshot_id=snapshot.id)
    assert pinned == snapshot.id and digest == snapshot.source_revision and view.id == snapshot.scenario_id
    holds = conn.execute(select(ledger.reservations).where(ledger.reservations.c.decision_id == decision.id)).all()
    assert len(holds) == len(decision.plan.moves) > 0
reproduce(run.id)
print("0007 → head: original snapshot, decision, resource holds and replay verified")

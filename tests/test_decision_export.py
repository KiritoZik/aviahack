"""Exports preserve a booked plan and filter execution evidence by the requested cutoff."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select

ROOT = Path(__file__).resolve().parents[1]
BASE = "/api/v1/carrier"


class DecisionExportTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": str(directory / "export.sqlite3"),
            "ARCTICFLOW_PILOT_TOKEN": "export-test-key",
            "ARCTICFLOW_PILOT_ACTOR": "export-test-dispatcher",
        }))
        from arcticflow.api import carrier, decision_export
        from arcticflow.monitoring import carrier_ledger, seed

        self.engine = create_engine(f"sqlite+pysqlite:///{directory / 'export.sqlite3'}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(carrier, "engine", self.engine))
        self.records = carrier_ledger.records
        self.records.metadata.create_all(self.engine)
        seed.load(ROOT / "data/synthetic/catalog.json", self.engine)
        app = FastAPI()
        app.include_router(carrier.router)
        app.include_router(decision_export.router)
        self.client = self.enterContext(TestClient(app))
        self.auth = {"Authorization": "Bearer export-test-key"}

    def post(self, endpoint, payload):
        response = self.client.post(BASE + endpoint, json=payload, headers=self.auth)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def export(self, identifier, as_of, auth):
        return self.client.get(
            f"{BASE}/decisions/{identifier}/export", params={"as_of": as_of}, headers=auth,
        )

    def test_attachment_uses_saved_version_and_includes_act_at_exact_cutoff(self):
        demo = self.client.get(BASE + "/demo").json()
        sounding = self.post("/events", demo["observation"])
        snapshot = self.post("/snapshots", {"as_of": demo["as_of"], "event_id": sounding["id"]})
        run = self.post("/planning-runs", {"snapshot_id": snapshot["id"]})
        decision = self.post("/decisions", {
            "planning_run_id": run["id"], "strategy": "critical", "reason": "Сохранить критическую партию",
        })
        lot = decision["plan"]["rows"][0]["lot"]
        cutoff = "2026-09-25T01:00:00Z"
        act = self.post("/execution-events", {
            "decision_id": decision["id"], "lot_id": lot, "source_ref": "Учебный акт экспорта № 1",
            "accepted_kg": 2000, "occurred_at": decision["plan"]["acceptance_at"],
            "published_at": decision["plan"]["acceptance_at"], "known_at": cutoff,
        })
        self.post("/events", {
            **demo["observation"],
            "observed_at": "2026-09-23T12:00:00Z", "published_at": "2026-09-23T12:01:00Z",
            "known_at": "2026-09-23T12:02:00Z", "source_ref": "Поздний учебный промер", "depth_cm": 93,
        })
        with self.engine.connect() as connection:
            before_count = connection.scalar(select(func.count()).select_from(self.records))
        self.assertEqual(self.export(decision["id"], cutoff, {}).status_code, 401)
        self.assertEqual(self.export("missing-decision", cutoff, self.auth).status_code, 404)
        early = self.export(decision["id"], "2026-09-25T00:59:59Z", self.auth)
        latest = self.export(decision["id"], cutoff, self.auth)
        self.assertEqual((early.status_code, latest.status_code), (200, 200), latest.text)
        self.assertEqual(latest.headers["cache-control"], "no-store")
        self.assertEqual(latest.headers["content-disposition"], 'attachment; filename="arcticflow-decision.json"')
        before, after = early.json(), latest.json()
        self.assertEqual(before["executions"], [])
        self.assertEqual(after["executions"], [act])
        self.assertEqual(after["executions_as_of"], cutoff)
        self.assertEqual(after["snapshot"], snapshot)
        self.assertEqual(after["decision"], decision)
        self.assertEqual(after["decision"]["plan"]["total_cost_rub"], 589000)
        self.assertEqual(after["sources"], before["sources"])
        self.assertIn(sounding["id"], {row["event_id"] for row in after["sources"]["manual_soundings"]})
        self.assertTrue(all(row["depth_cm"] != 93 for row in after["sources"]["manual_soundings"]))
        early_balance = next(row for row in before["assignment_balances"] if row["lot_id"] == lot)
        latest_balance = next(row for row in after["assignment_balances"] if row["lot_id"] == lot)
        self.assertEqual(early_balance["outstanding_kg"], 8000)
        self.assertEqual(latest_balance["outstanding_kg"], 6000)
        with self.engine.connect() as connection:
            self.assertEqual(connection.scalar(select(func.count()).select_from(self.records)), before_count)

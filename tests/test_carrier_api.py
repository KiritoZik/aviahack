import os
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select

ROOT = Path(__file__).resolve().parents[1]
BASE = "/api/v1/carrier"
EARLY = "2026-09-22T01:00:00Z"


class CarrierApiTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        key = "isolated-carrier-test-key"
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": str(directory / "demo.sqlite3"),
            "ARCTICFLOW_PILOT_TOKEN": key,
            "ARCTICFLOW_PILOT_ACTOR": "carrier-test-operator",
        }))
        from arcticflow.api import carrier, main
        from arcticflow.monitoring import carrier_ledger, seed

        self.engine = create_engine(f"sqlite+pysqlite:///{directory / 'demo.sqlite3'}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(carrier, "engine", self.engine))

        @event.listens_for(self.engine, "connect")
        def enforce_foreign_keys(connection, _):
            connection.execute("PRAGMA foreign_keys = ON").close()

        carrier_ledger.records.metadata.create_all(self.engine)
        seed.load(ROOT / "data/synthetic/catalog.json", self.engine)
        self.records = carrier_ledger.records
        self.client = self.enterContext(TestClient(main.app))
        self.auth = {"Authorization": f"Bearer {key}"}
        self.demo = self.expect(self.client.get(BASE + "/demo"))
        self.observation = self.demo["observation"]

    def expect(self, response, status=200):
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def post(self, endpoint, payload, status=200):
        return self.expect(self.client.post(BASE + endpoint, json=payload, headers=self.auth), status)

    def snapshot(self, as_of, event_id=None):
        return self.post("/snapshots", {"as_of": as_of, "event_id": event_id})

    def planning_run(self, snapshot):
        return self.post("/planning-runs", {"snapshot_id": snapshot["id"]})

    def act(self, decision, **updates):
        plan = decision["plan"]
        end = plan["acceptance_at"]
        return {
            "decision_id": decision["id"], "lot_id": plan["rows"][0]["lot"], "accepted_kg": 2000,
            "occurred_at": end, "published_at": end, "known_at": "2026-09-25T01:00:00Z",
            "source_ref": "Учебный акт Усть-Куйги № 01",
        } | updates

    def test_public_preview_and_unauthenticated_write(self):
        self.assertEqual(self.demo["label"], "Северный Альянс")
        before, after = (self.demo["preview"][name] for name in ("before", "after"))
        self.assertEqual((before["baseline"]["delivered_kg"], after["baseline"]["delivered_kg"]), (9000, 4000))
        self.assertEqual([plan["strategy"] for plan in after["plans"]], ["critical", "direct_cost", "total_cost"])
        self.assertTrue(all((plan["delivered_kg"], plan["direct_cost_rub"], plan["total_cost_rub"]) == (8000, 169000, 589000) for plan in after["plans"]))
        self.assertEqual(self.demo["preview"]["event"]["availability_basis"], "replay_clock")
        self.assertIsNone(self.demo["preview"]["event"]["received_at"])
        early = self.expect(self.client.post(BASE + "/preview", params={"as_of": EARLY}, json=self.observation))
        self.assertIsNone(early["event"])
        self.assertEqual(early["before"], early["after"])
        self.expect(self.client.post(BASE + "/events", json=self.observation), 401)
        self.post("/events", self.observation | {"known_at": EARLY}, 422)
        with self.engine.connect() as connection:
            self.assertEqual(connection.scalar(select(func.count()).select_from(self.records)), 0)

    def test_replay_chain_early_snapshot_immutability_and_confirmed_receipts(self):
        early = self.snapshot(EARLY)
        reception_started = datetime.now(UTC)
        observation = self.post("/events", self.observation)
        self.assertGreaterEqual(datetime.fromisoformat(observation["received_at"]), reception_started)
        self.assertEqual(observation, self.post("/events", self.observation))
        self.post("/events", self.observation | {"depth_cm": 93}, 409)
        self.assertEqual(self.snapshot(EARLY, observation["id"]), early)
        current = self.snapshot(self.demo["as_of"], observation["id"])
        self.assertEqual(self.snapshot(self.demo["as_of"], observation["id"]), current)
        run = self.planning_run(current)
        self.assertEqual(run, self.planning_run(current))
        self.assertEqual(run, self.expect(self.client.get(BASE + "/planning-runs/" + run["id"], headers=self.auth)))
        self.expect(self.client.get(BASE + "/planning-runs/" + run["id"]), 401)

        # A registered sounding with later scenario availability cannot displace the pinned sounding.
        self.post("/events", self.observation | {
            "observed_at": "2026-09-22T08:00:00Z", "published_at": "2026-09-22T08:15:00Z",
            "known_at": "2026-09-22T08:30:00Z", "source_ref": "Учебный поздний промер", "depth_cm": 93,
        })
        decision_body = {"planning_run_id": run["id"], "strategy": "critical", "reason": "Общий рейс и доступный резерв"}
        decision = self.post("/decisions", decision_body)
        self.assertEqual(decision, self.post("/decisions", decision_body))
        self.post("/decisions", decision_body | {"strategy": "baseline"}, 409)

        next_run = self.planning_run(self.snapshot("2026-09-22T03:31:00Z", observation["id"]))
        blocked = self.post("/decisions", decision_body | {"planning_run_id": next_run["id"]}, 409)
        self.assertEqual(blocked["detail"], "carrier_manifest_already_assigned")

        too_early = self.act(decision, occurred_at="2026-09-22T05:00:00Z")
        self.assertEqual(self.post("/execution-events", too_early, 422)["detail"], "carrier_acceptance_precedes_shipment")
        partial = self.act(decision)
        recorded = self.post("/execution-events", partial)
        self.assertEqual(recorded["kind"], "final")
        self.assertEqual(recorded, self.post("/execution-events", partial))
        self.post("/execution-events", partial | {"accepted_kg": 3000}, 409)
        self.post("/execution-events", partial | {"source_ref": "Учебный акт № 02", "accepted_kg": 6001}, 409)
        self.post("/execution-events", partial | {"source_ref": "Учебный акт № 02", "accepted_kg": 6000})

        self.assertEqual(self.snapshot(EARLY), early)
        self.assertEqual(self.snapshot(self.demo["as_of"], observation["id"]), current)
        before_notice = self.planning_run(self.snapshot("2026-09-24T17:00:00Z"))["preview"]["after"]
        after_notice = self.planning_run(self.snapshot(partial["known_at"]))["preview"]["after"]
        self.assertEqual(before_notice["baseline"]["rows"][0]["requested_kg"], 8000)
        self.assertEqual(after_notice["baseline"]["rows"][0]["requested_kg"], 0)

    def test_freshness_changes_only_for_visible_observations(self):
        observation = self.post("/events", self.observation)
        snapshot = self.snapshot("2026-09-22T03:59:00Z", observation["id"])
        first = self.planning_run(snapshot)
        newer = self.post("/events", self.observation | {
            "observed_at": "2026-09-22T03:35:00Z", "published_at": "2026-09-22T03:40:00Z",
            "known_at": "2026-09-22T03:45:00Z", "depth_cm": 93, "source_ref": "Учебное уточнение промера",
        })
        payload = {"planning_run_id": first["id"], "strategy": "critical", "reason": "Проверка актуальности"}
        self.assertEqual(self.post("/decisions", payload, 409)["detail"], "carrier_snapshot_stale")
        self.assertEqual(first, self.planning_run(snapshot))
        fresh_snapshot = self.snapshot(snapshot["as_of"], newer["id"])
        self.assertEqual(fresh_snapshot["prior_event_id"], observation["id"])
        fresh = self.planning_run(fresh_snapshot)
        self.assertEqual(fresh["preview"]["before"]["trips"][0]["depth_cm"], 104)
        self.assertEqual(fresh["preview"]["after"]["trips"][0]["depth_cm"], 93)
        self.assertEqual(fresh["preview"]["before"]["plans"][0]["delivered_kg"], 8000)
        self.assertEqual(fresh["preview"]["after"]["plans"][0]["delivered_kg"], 1000)


if __name__ == "__main__":
    unittest.main()

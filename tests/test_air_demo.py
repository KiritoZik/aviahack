"""One training flight through the same plans, bookings, export and receipt."""

import os
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

ROOT = Path(__file__).resolve().parents[1]
SCENARIO = "september-yana-air-v1"
BEFORE = "2026-09-23T23:59:59Z"
READY = "2026-09-24T00:00:00Z"


class AirDemoTests(unittest.TestCase):
    def setUp(self):
        from arcticflow.api import carrier, decisions, diagnostics, main
        from arcticflow.monitoring import carrier_ledger, seed

        directory = Path(self.enterContext(TemporaryDirectory()))
        engine = create_engine(f"sqlite+pysqlite:///{directory / 'air.sqlite3'}")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_PILOT_TOKEN": "aviation-demo-test-key",
            "ARCTICFLOW_PILOT_ACTOR": "aviation-demo-operator",
        }))
        for module in (carrier, decisions, diagnostics):
            self.enterContext(patch.object(module, "engine", engine))
        carrier_ledger.records.metadata.create_all(engine)
        seed.load(ROOT / "data/synthetic/catalog.json", engine)
        self.client = self.enterContext(TestClient(main.app))
        self.auth = {"Authorization": "Bearer aviation-demo-test-key"}

    def expect(self, response, code=200):
        self.assertEqual(response.status_code, code, response.text)
        return response.json()

    def post(self, endpoint, payload, code=200):
        return self.expect(self.client.post(f"/api/v1/carrier/{endpoint}", headers=self.auth, json=payload), code)

    def test_training_aircraft_dispatch_and_acceptance(self):
        def preview(cutoff):
            return self.expect(self.client.get("/api/v1/carrier/seasonal-preview", params={
                "scenario_id": SCENARIO, "as_of": cutoff,
            }))

        early, late = (preview(cutoff) for cutoff in (BEFORE, READY))
        self.assertEqual(early["after"]["trips"][0]["status"], "conditional")
        self.assertFalse(early["after"]["plans"])
        self.assertFalse(late["before"]["plans"])
        self.assertEqual(len(late["after"]["plans"]), 3)
        plan = late["after"]["plans"][0]
        self.assertEqual((plan["delivered_kg"], plan["remaining_kg"], plan["direct_cost_rub"]), (2500, 5500, 255_000))
        move, = plan["moves"]
        self.assertEqual(move["volume_m3"], 5)
        self.assertIsNone(move["draft_cm"])
        reservation, = move["reservations"]
        self.assertEqual((reservation["start"], reservation["end"]), (
            "2026-09-24T02:00:00Z", "2026-09-24T09:00:00Z",
        ))
        self.assertEqual([x["limit_kind"] for x in move["leg_limits"]], ["air", "wind"])
        self.assertEqual((move["actions"][0]["mode"], move["actions"][0]["operation"]), ("air", "transport"))

        snapshot = self.post("snapshots", {"scenario_id": SCENARIO, "as_of": READY})
        edition = self.expect(self.client.get(
            f"/api/v1/carrier/snapshots/{snapshot['id']}/seasonal-evidence",
            headers=self.auth, params={"as_of": READY},
        ))
        self.assertEqual([doc["record_id"] for doc in edition["records"]], ["AIR-DEMO-A-20260924"])
        run = self.post("planning-runs", {"snapshot_id": snapshot["id"]})
        self.assertEqual(run["preview"], late)
        decision = self.post("decisions", {
            "planning_run_id": run["id"], "strategy": "critical", "reason": "Учебное подтверждение борта и площадок",
        })
        lot = plan["rows"][0]["lot"]
        act = {
            "decision_id": decision["id"], "lot_id": lot, "source_ref": "Учебный акт борта А, частичная приёмка",
            "accepted_kg": 1000, "occurred_at": "2026-09-24T08:59:59Z",
            "published_at": "2026-09-24T09:10:00Z", "known_at": "2026-09-24T09:12:00Z",
        }
        self.post("execution-events", act, 422)
        act["occurred_at"] = "2026-09-24T09:00:00Z"
        recorded = self.post("execution-events", act)
        self.assertEqual(self.post("execution-events", act), recorded)
        export = self.expect(self.client.get(f"/api/v1/carrier/decisions/{decision['id']}/export", headers=self.auth,
                                             params={"as_of": act["known_at"]}))
        self.assertEqual(export["schema_version"], "carrier-decision-export-v1")
        live_view = self.expect(self.client.get(f"/api/v1/scenarios/{SCENARIO}/snapshot", params={
            "as_of": act["known_at"], "point": "ust-kuyga", "cargo": "food",
        }))
        row, = live_view["lot_states"]
        self.assertEqual((row["accepted_kg"], row["remaining_kg"]), (1000, 7000))

    def test_air_clearance_and_wind_must_cover_the_flight(self):
        from arcticflow.monitoring.carrier_replay import input_pair
        from contracts.decision import Bundle, Period
        from logistics.routing.event_replan import solve_event_replan

        bundle = Bundle.model_validate_json((ROOT / f"data/synthetic/{SCENARIO}.json").read_bytes())
        _, planned = input_pair(bundle, datetime.fromisoformat(READY), None, [])
        trip, = planned.trips
        weather, = planned.scenarios
        condition, = weather.conditions
        clearance, = planned.seasonal_notices
        incomplete_end = trip.path.legs[0].end - timedelta(seconds=1)

        for scenario, notices, expected in (
            (weather, [clearance.model_copy(update={"end": incomplete_end})], "conditional"),
            (weather.model_copy(update={"conditions": [condition.model_copy(update={
                "validity": Period(start=condition.validity.start, end=incomplete_end),
            })]}), [clearance], "conditional"),
            (weather.model_copy(update={"conditions": [condition.model_copy(update={
                "wind_m_s": 9,
            })]}), [clearance], "excluded"),
        ):
            with self.subTest(expected=expected):
                result = solve_event_replan(planned.model_copy(update={
                    "scenarios": [scenario], "seasonal_notices": notices,
                }))
                self.assertEqual(result.trips[0].status, expected)
                self.assertEqual(result.baseline.delivered_kg, 0)
                self.assertFalse(result.plans)

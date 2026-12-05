"""One recorded resource disruption changes only the slices that know about it."""

from datetime import datetime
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
SCENARIO = "winter-yana-v1"
VEHICLE = "winter-truck-01"
INITIAL = "2026-12-05T00:00:00Z"
REPORTED = "2026-12-05T00:02:00Z"


class SeasonalResourceEventTests(unittest.TestCase):
    def setUp(self):
        path = str(Path(self.enterContext(TemporaryDirectory())) / "outages.sqlite3")
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": path,
            "ARCTICFLOW_PILOT_TOKEN": "seasonal-outage-test-key",
            "ARCTICFLOW_PILOT_ACTOR": "seasonal-outage-dispatcher",
        }))
        from arcticflow.api import carrier, resource_events, seasonal
        from arcticflow.monitoring import carrier_ledger, seed

        self.engine = create_engine(f"sqlite+pysqlite:///{path}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(carrier, "engine", self.engine))
        self.ledger = carrier_ledger
        self.ledger.records.metadata.create_all(self.engine)
        seed.load(ROOT / "data/synthetic/catalog.json", self.engine)
        app = FastAPI()
        app.include_router(carrier.router)
        app.include_router(resource_events.router)
        app.include_router(seasonal.router)
        self.client = self.enterContext(TestClient(app))
        self.auth = {"Authorization": "Bearer seasonal-outage-test-key"}

    def get(self, route, *, status=200, **params):
        response = self.client.get(BASE + route, headers=self.auth, params=params)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def post(self, route, payload, status=200):
        response = self.client.post(BASE + route, headers=self.auth, json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def snapshot(self, as_of):
        return self.post("/snapshots", {"scenario_id": SCENARIO, "as_of": as_of})

    def planning_run(self, snapshot):
        return self.post("/planning-runs", {"snapshot_id": snapshot["id"]})

    def preview(self, cutoff):
        return self.get("/seasonal-preview", scenario_id=SCENARIO, as_of=cutoff)

    def test_outage_block_is_dated_and_reservation_remains_in_place(self):
        initial = self.snapshot(INITIAL)
        initial_run = self.planning_run(initial)
        chosen = self.post("/decisions", {
            "planning_run_id": initial_run["id"], "strategy": "critical", "reason": "Забронировать общий рейс",
        })
        self.assertEqual(chosen["plan"]["delivered_kg"], 8000)
        edge = {
            "scenario_id": SCENARIO, "resource_id": VEHICLE,
            "source_ref": "Учебный акт · ресурс доступен с начала подготовки",
            "known_at": "2026-12-05T00:01:00Z", "use_registration_clock": False,
            "validity": {"start": "2026-12-05T01:00:00Z", "end": "2026-12-05T02:00:00Z"},
        }
        self.post("/resource-events", edge)
        self.assertEqual(self.preview(REPORTED)["after"]["plans"][0]["delivered_kg"], 8000)
        frozen_before = self.snapshot(REPORTED)
        before_run = self.planning_run(frozen_before)
        failure = {
            **edge, "source_ref": "Учебный акт · отказ во время движения",
            "known_at": REPORTED,
            "validity": {"start": "2026-12-05T05:30:00Z", "end": "2026-12-05T06:00:00Z"},
        }
        self.assertEqual(self.client.post(BASE + "/resource-events", json=failure).status_code, 401)
        self.post("/resource-events", failure | {"resource_id": "unrelated-vehicle"}, 422)
        self.post("/resource-events", failure | {"scenario_id": "yana-food-v2"}, 422)
        record = self.post("/resource-events", failure)
        self.assertEqual(record, self.post("/resource-events", failure))
        self.post("/resource-events", failure | {"known_at": INITIAL}, 409)
        self.assertEqual(self.preview("2026-12-05T00:01:59Z")["after"]["plans"][0]["delivered_kg"], 8000)
        self.assertEqual(self.get("/snapshots/" + initial["id"]), initial)
        self.assertEqual(self.get("/planning-runs/" + initial_run["id"]), initial_run)
        stale = self.post("/decisions", {
            "planning_run_id": before_run["id"], "strategy": "critical", "reason": "Старый расчёт",
        }, 409)
        self.assertEqual(stale["detail"], "carrier_snapshot_stale")

        live_events = self.get("/resource-events", scenario_id=SCENARIO, as_of=REPORTED)
        saved_events = self.get("/resource-events", scenario_id=SCENARIO, as_of=REPORTED, snapshot_id=frozen_before["id"])
        self.assertEqual([item["source_ref"] for item in saved_events["events"]], [edge["source_ref"]])
        self.assertEqual([item["source_ref"] for item in live_events["events"]], [edge["source_ref"], failure["source_ref"]])
        self.assertEqual(live_events["resources"][0]["id"], VEHICLE)
        latest = self.snapshot(REPORTED)
        self.assertNotEqual(latest["id"], frozen_before["id"])
        with self.engine.connect() as conn:
            states = self.ledger.jobs.c
            self.assertEqual(conn.scalar(select(states.status).where(states.snapshot_id == latest["id"])), "queued")
            self.assertEqual(conn.scalar(select(func.count()).select_from(self.ledger.reservations)), 1)
        result = self.planning_run(latest)["preview"]["after"]
        self.assertEqual(result["status"], "closed")
        self.assertEqual(result["plans"], [])
        plan = result["baseline"]
        self.assertEqual(plan["delivered_kg"], 0)
        self.assertEqual(plan["remaining_kg"], 8000)
        self.assertEqual(plan["moves"], [])
        held = plan["retained_moves"][0]
        self.assertEqual(held["reservations"], chosen["plan"]["moves"][0]["reservations"])
        limits = [limit for limit in held["leg_limits"] if limit["limit_kind"] == "resource"]
        self.assertEqual(len(limits), 1)
        self.assertEqual(limits[0]["max_kg"], 0)
        self.assertEqual(limits[0]["source_ref"], failure["source_ref"])
        self.assertEqual(limits[0]["known_at"], REPORTED)

    def test_server_receipt_sets_visible_time(self):
        result = self.post("/resource-events", {
            "scenario_id": SCENARIO, "resource_id": VEHICLE,
            "source_ref": "Зарегистрированный документ об отказе",
            "validity": {"start": "2026-12-05T03:00:00Z", "end": "2026-12-05T09:00:00Z"},
        })
        self.assertEqual(result["availability_basis"], "server_receipt")
        self.assertEqual(datetime.fromisoformat(result["known_at"]), datetime.fromisoformat(result["received_at"]))
        pinned = self.get("/resource-events", scenario_id=SCENARIO, as_of=INITIAL)
        self.assertEqual(pinned["events"], [])
        current = self.get("/resource-events", scenario_id=SCENARIO, as_of=result["known_at"])
        self.assertEqual(current["events"], [result])

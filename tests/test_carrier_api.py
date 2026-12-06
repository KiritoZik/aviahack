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

    def test_reference_hour_leaves_the_rest_of_the_route_at_the_original_depth(self):
        data = self.expect(self.client.get(BASE + "/demo", params={"first_hour_depth_cm": 93}))
        preview = data["preview"]
        self.assertEqual(data["observation"]["depth_cm"], 104)
        for side, expected in (("before", (8000, 7000, 169000)), ("after", (4000, 11000, 68000))):
            plan = next(p for p in preview[side]["plans"] if p["strategy"] == "critical")
            self.assertEqual((plan["delivered_kg"], plan["remaining_kg"], plan["direct_cost_rub"]), expected)
        shared = next(t for t in preview["after"]["trips"] if t["path_id"] == "yana-shared-voyage")
        limits = [item for item in shared["leg_limits"] if item["limit_kind"] == "depth"]
        self.assertEqual([(item["start"], item["end"], item["depth_cm"]) for item in limits], [
            ("2026-09-23T00:00:00Z", "2026-09-23T01:00:00Z", 93),
            ("2026-09-23T01:00:00Z", "2026-09-23T12:00:00Z", 104),
        ])

    def test_limiting_document_is_not_the_latest_sounding_on_the_reach(self):
        start, split, end = (f"2026-09-23T{hour}:00:00Z" for hour in ("00", "01", "12"))
        segment = self.demo["preview"]["event"]["segment"]

        def register(name, depth, left, right, minute):
            return self.post("/events", self.observation | {
                "schema_version": 2, "segment": segment, "validity": {"start": left, "end": right},
                "depth_cm": depth, "source_ref": f"{name} · https://example.org/{name}",
                "known_at": f"2026-09-22T03:{minute}:00Z",
            })

        first = register("A", 93, start, split, 20)
        latest = register("B", 130, split, end, 25)
        register("late", 70, start, end, 35)
        snapshot = self.snapshot(self.observation["known_at"])
        self.assertEqual(snapshot["event_id"], latest["id"])
        preview = self.planning_run(snapshot)["preview"]
        trip = next(t for t in preview["after"]["trips"] if t["path_id"] == "yana-shared-voyage")
        self.assertEqual((trip["status"], trip["depth_cm"]), ("excluded", 93))
        self.assertEqual((trip["event_id"], trip["event_source_ref"]), (first["id"], first["source_ref"]))
        limit = trip["leg_limits"][trip["limiting_depth_index"]]
        self.assertEqual((limit["source_ref"], limit["known_at"], limit["segment"], limit["start"], limit["end"]),
                         (first["source_ref"], first["known_at"], segment, start, split))
        self.assertEqual([(row["depth_cm"], row["source_ref"]) for row in trip["leg_limits"]
                          if row["limit_kind"] == "depth"], [(93, first["source_ref"]), (130, latest["source_ref"])])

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
        self.assertEqual(self.expect(self.client.get(BASE + "/snapshots/" + current["id"], headers=self.auth)), current)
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
        self.assertEqual(self.expect(self.client.get(BASE + "/snapshots/" + current["id"], headers=self.auth)), current)
        before_notice = self.planning_run(self.snapshot("2026-09-24T17:00:00Z"))["preview"]["after"]
        after_notice = self.planning_run(self.snapshot(partial["known_at"]))["preview"]["after"]
        self.assertEqual(before_notice["baseline"]["rows"][0]["requested_kg"], 8000)
        self.assertEqual(after_notice["baseline"]["rows"][0]["requested_kg"], 0)

    def test_queue_recovers_expired_claim_and_reports_calculation_failure(self):
        from arcticflow.monitoring import carrier_ledger as ledger, planning_worker
        frozen = self.snapshot(EARLY)
        body = {"snapshot_id": frozen["id"]}
        queued = self.post("/jobs", body)
        self.assertEqual(queued["status"], "queued")
        with self.engine.begin() as conn:
            conn.execute(ledger.jobs.update().where(ledger.jobs.c.id == queued["id"]).values(
                status="running", lease_token="abandoned", lease_until=datetime(2020, 1, 1, tzinfo=UTC)))
        self.assertTrue(planning_worker.work_once(self.engine))
        self.assertEqual(self.post("/jobs", body)["status"], "succeeded")
        other = self.snapshot("2026-09-22T02:00:00Z")
        failed = self.post("/jobs", {"snapshot_id": other["id"]})
        with patch.object(planning_worker, "calculate_preview", side_effect=ValueError("test calculation failure")):
            with self.assertLogs(level="ERROR"):
                self.assertTrue(planning_worker.work_once(self.engine, failed["id"]))
        state = self.expect(self.client.get(BASE + "/jobs/" + failed["id"], headers=self.auth))
        self.assertEqual((state["status"], state["error"]), ("failed", "test calculation failure"))

    def test_final_receipt_cannot_leave_transferred_stock_on_settled_path(self):
        ind = "demo-indigirka-coal-v1"
        self.post("/snapshots", {"scenario_id": ind, "as_of": EARLY, "point": "chokurdakh", "cargo": "coal"}, 422)
        frozen = self.post("/snapshots", {"scenario_id": ind, "as_of": EARLY, "point": "belaya-gora", "cargo": "coal"})
        run = self.planning_run(frozen)
        decision = self.post("/decisions", {"planning_run_id": run["id"], "strategy": "critical", "reason": "Перевалка"})
        move = next(m for m in decision["plan"]["moves"] if m["path_id"] == "lighter")
        when = move["acceptance_at"]
        act = self.act(decision, lot_id="demo-coal-lot", path_id="lighter", accepted_kg=move["kg"],
                       occurred_at=when, published_at=when, known_at=when)
        self.post("/execution-events", act)
        transfer = next(a for a in move["actions"] if a["operation"] == "transfer")
        replay = act | {"kind": "transfer", "node": transfer["destination"], "source_ref": "Поздняя перевалка",
                        "accepted_kg": 2000, "occurred_at": transfer["end"]}
        error = self.post("/execution-events", replay, 409)
        self.assertEqual(error["detail"], "carrier_transfer_conflicts_with_final_act")

    def test_pinned_monitoring_filters_match_original_scenario(self):
        from arcticflow.api import decisions
        ind = "demo-indigirka-coal-v1"
        query = {"as_of": EARLY, "point": "belaya-gora", "cargo": "coal"}
        pinned = self.post("/snapshots", {"scenario_id": ind, **query})
        url = f"/api/v1/scenarios/{ind}/snapshot"
        with patch.object(decisions, "engine", self.engine):
            query["snapshot_id"] = pinned["id"]
            self.assertEqual(self.expect(self.client.get(url, params=query))["snapshot_id"], pinned["id"])
            self.expect(self.client.get(url, params=query | {"point": "chokurdakh"}), 409)

    def test_registered_sounding_is_visible_and_frozen_across_monitoring_views(self):
        from arcticflow.api import decisions
        endpoint = "/api/v1/scenarios/yana-food-v2/snapshot"
        params = dict(point="ust-kuyga", cargo="food", as_of="2026-09-22T03:59:00Z")
        with patch.object(decisions, "engine", self.engine):
            old = self.snapshot(params["as_of"])
            initial = self.expect(self.client.get(endpoint, params=params))
            self.post("/events", self.observation)
            current = self.expect(self.client.get(endpoint, params=params))
            self.assertNotEqual(initial["snapshot_id"], current["snapshot_id"])
            def soundings(view):
                return [(x["value"], x["source_ref"]) for x in view["evidence"] if x["measure"] == "dispatcher_sounding_depth"]
            self.assertEqual(soundings(current), [("104", self.observation["source_ref"])])
            self.assertEqual(soundings(self.expect(self.client.get(endpoint, params=params | {"as_of": EARLY}))), [])
            historical = self.expect(self.client.get(endpoint, params=params | {"snapshot_id": old["id"]}))
            self.assertEqual(soundings(historical), [])
            captured = self.snapshot(params["as_of"])
            self.post("/events", self.observation | {"published_at": "2026-09-22T03:35:00Z",
                      "known_at": "2026-09-22T03:40:00Z", "depth_cm": 93, "source_ref": "Уточнение глубины"})
            frozen = self.expect(self.client.get(endpoint, params=params | {"snapshot_id": captured["id"]}))
            self.assertEqual(soundings(frozen), soundings(current))

    def test_manual_sounding_uses_its_reach_validity_and_cutoff(self):
        import json
        from arcticflow.api import decisions
        from arcticflow.monitoring import carrier_ledger as ledger

        fixture = json.loads((ROOT / "data/fixtures/indigirka-carrier-sounding.json").read_text())
        observation = fixture.pop("observation")
        scenario_id = fixture.pop("scenario_id")
        cutoff = observation["known_at"]
        early = "2026-09-21T23:59:59Z"
        reaches = self.expect(self.client.get(BASE + "/sounding-reaches", params={"scenario_id": scenario_id, "as_of": cutoff}))
        self.assertIn(observation["segment"], {reach["segment"] for reach in reaches["reaches"]})
        self.assertNotIn("demo-berth", {reach["segment"] for reach in reaches["reaches"]})
        self.post("/events", observation | {"segment": "demo-berth"}, 422)
        self.post("/events", observation | {"validity": {"start": cutoff, "end": cutoff}}, 422)
        self.post("/events", observation | {"validity": {"start": early, "end": cutoff},
                                            "observed_at": cutoff, "published_at": cutoff}, 422)
        event = self.post("/events", observation)
        self.assertEqual(self.post("/events", observation), event)
        self.post("/events", observation | {"depth_cm": 176}, 409)
        self.assertEqual(event["validity"], observation["validity"])
        self.assertEqual(event["schema_version"], 2)

        with self.engine.connect() as conn:
            queued = [ledger.read_record(conn, "snapshot", sid) for sid in conn.scalars(select(ledger.jobs.c.snapshot_id))]
            self.assertEqual([row["scenario_id"] for row in queued], [scenario_id])
            self.assertEqual(queued[0]["event_id"], event["id"])
            self.assertEqual(queued[0]["after_input"]["events"][0]["validity"], observation["validity"])

        self.post("/snapshots", {"event_id": event["id"], "as_of": cutoff}, 422)
        self.assertIsNone(self.snapshot(cutoff)["event_id"])
        old = self.post("/snapshots", {"scenario_id": scenario_id, "as_of": early, "event_id": event["id"]})
        self.assertIsNone(old["event_id"])
        view = self.post("/snapshots", {"scenario_id": scenario_id, "as_of": cutoff, **fixture})
        result = self.planning_run(view)["preview"]
        self.assertEqual(result["event"]["id"], event["id"])

        def route_depths(calculation):
            return {limit["segment"]: limit for trip in calculation["trips"] for limit in trip["leg_limits"]
                    if limit["limit_kind"] == "depth"}
        self.assertIsNone(route_depths(result["before"])[observation["segment"]]["depth_cm"])
        depths = route_depths(result["after"])
        self.assertEqual(depths[observation["segment"]]["depth_cm"], 175)
        self.assertEqual(depths[observation["segment"]]["source_ref"], observation["source_ref"])
        self.assertEqual(depths["demo-shallow"]["depth_cm"], 180)

        latter = self.post("/events", observation | {
            "segment": "demo-main-channel", "source_ref": "Второй промер", "depth_cm": 120,
            "known_at": "2026-09-22T00:00:01Z",
            "validity": {"start": "2026-09-25T00:00:00Z", "end": "2026-09-26T12:00:00Z"},
        })
        new = self.post("/snapshots", {"scenario_id": scenario_id, "as_of": latter["known_at"], **fixture})
        self.assertEqual((new["event_id"], new["prior_event_id"]), (latter["id"], event["id"]))
        latest = self.planning_run(new)["preview"]
        self.assertEqual(route_depths(latest["after"])[observation["segment"]]["depth_cm"], 175)
        self.assertEqual(route_depths(latest["after"])["demo-main-channel"]["depth_cm"], 120)
        self.assertEqual(self.planning_run(view)["preview"], result)

        with patch.object(decisions, "engine", self.engine):
            url = f"/api/v1/scenarios/{scenario_id}/snapshot"
            def observations(at):
                report = self.expect(self.client.get(url, params=fixture | {"as_of": at}))
                return [item for item in report["evidence"] if item["measure"] == "dispatcher_sounding_depth"]
            self.assertEqual(observations(early), [])
            captured, = observations(cutoff)
            self.assertEqual(captured["period"], observation["validity"])
            self.assertEqual(captured["observed_at"], observation["observed_at"])
            self.assertEqual(len(observations(latter["known_at"])), 2)

    def test_manual_sounding_can_precede_manifest(self):
        from arcticflow.monitoring import carrier_ledger as ledger

        scenario = "yana-food-v2"
        segment = self.demo["preview"]["event"]["segment"]
        early = "2026-09-21T23:59:59Z"
        ready = "2026-09-22T00:00:00Z"
        observation = self.observation | {
            "schema_version": 2, "segment": segment, "source_ref": "Промер до публикации манифеста",
            "observed_at": "2026-09-21T23:00:00Z", "published_at": "2026-09-21T23:30:00Z", "known_at": early,
            "validity": {"start": "2026-09-23T00:00:00Z", "end": "2026-09-24T06:00:00Z"},
        }
        saved = self.post("/events", observation)
        self.assertEqual(self.post("/events", observation), saved)
        with self.engine.connect() as conn:
            self.assertEqual(list(conn.scalars(select(ledger.jobs.c.id))), [])
        early_response = self.post("/snapshots", {"scenario_id": scenario, "as_of": early}, 422)
        self.assertIn("Манифест перевозчика", early_response["detail"])
        frozen = self.snapshot(ready)
        self.assertEqual(frozen["event_id"], saved["id"])
        run = self.planning_run(frozen)
        self.assertEqual(run["preview"]["event"], saved)
        preview = self.expect(self.client.post(BASE + "/preview", params={"as_of": ready}, json=observation))
        self.assertEqual(preview["event"]["id"], saved["id"])

    def test_manual_preview_uses_all_visible_documents_at_cutoff(self):
        import json

        fixture = json.loads((ROOT / "data/fixtures/indigirka-carrier-sounding.json").read_text())
        first = fixture["observation"]
        event = self.post("/events", first)
        later = first | {
            "segment": "demo-main-channel", "source_ref": "Промер основного участка", "depth_cm": 120,
            "known_at": "2026-09-22T00:00:01Z",
            "validity": {"start": "2026-09-25T00:00:00Z", "end": "2026-09-26T12:00:00Z"},
        }
        self.post("/events", later)
        future = first | {
            "segment": "demo-feeder", "source_ref": "Поздний промер подхода", "depth_cm": 80,
            "known_at": "2026-09-22T00:00:02Z",
            "validity": {"start": "2026-09-24T00:00:00Z", "end": "2026-09-24T12:00:00Z"},
        }
        self.post("/events", future)

        def depths(calculation):
            return {limit["segment"]: limit["depth_cm"] for trip in calculation["trips"] for limit in trip["leg_limits"]
                    if limit["limit_kind"] == "depth"}
        params = {"scenario_id": fixture["scenario_id"], "as_of": later["known_at"]}
        preview = self.expect(self.client.post(BASE + "/preview", params=params, json=first))
        self.assertEqual(preview["event"]["id"], event["id"])
        self.assertEqual(depths(preview["before"])["demo-main-channel"], 120)
        self.assertEqual(depths(preview["before"])["demo-feeder"], 180)
        self.assertIsNone(depths(preview["before"])[first["segment"]])
        self.assertEqual(depths(preview["after"]), depths(preview["before"]) | {first["segment"]: first["depth_cm"]})

        reference = self.expect(self.client.post(BASE + "/preview", params=params | {"reference": True}, json=first))
        self.assertEqual(depths(reference["before"])["demo-main-channel"], 180)
        self.assertEqual(depths(reference["after"])[first["segment"]], first["depth_cm"])
        hidden = self.expect(self.client.post(BASE + "/preview", params=params, json=future))
        self.assertIsNone(hidden["event"])
        self.assertEqual(hidden["before"], hidden["after"])
        self.assertEqual(depths(hidden["before"]), depths(preview["after"]))

    def test_event_and_booking_schedule_every_related_manifest(self):
        import json
        import shutil
        from logistics.routing import event_replan_fixture
        from arcticflow.monitoring import carrier_ledger as ledger
        from arcticflow.monitoring.catalog import active_revisions, release_query, revisions, scenarios

        source_id = "yana-food-v2"
        other = "yana-shared-manifest"
        vessel_only = "same-ship-another-reach"
        directory = Path(self.enterContext(TemporaryDirectory()))
        shutil.copytree(ROOT / "data/synthetic/carrier", directory / "carrier")
        case = json.loads((directory / "carrier" / (source_id + ".json")).read_text())
        (directory / "carrier" / (other + ".json")).write_text(json.dumps(case | {"scenario_id": other}))
        (directory / "carrier" / (vessel_only + ".json")).write_text(json.dumps(case | {"scenario_id": vessel_only}))
        self.enterContext(patch.object(event_replan_fixture, "_data_dir", return_value=directory))
        with self.engine.begin() as conn:
            pub = conn.execute(release_query(source_id, None)).mappings().one()
            original = conn.execute(select(scenarios).where(scenarios.c.id == source_id)).mappings().one()
            for sid in [other, vessel_only]:
                conn.execute(scenarios.insert(), dict(original) | {"id": sid})
                bundle = pub["bundle"] | {"id": sid}
                if sid == vessel_only:
                    bundle = json.loads(json.dumps(bundle, ensure_ascii=False).replace(event_replan_fixture.YANA_CORRIDOR, "Другой участок"))
                digest = ledger.digest(bundle)
                conn.execute(revisions.insert().values(scenario_id=sid, digest=digest, scenario={}, bundle=bundle, outcomes=[]))
                conn.execute(active_revisions.insert().values(scenario_id=sid, digest=digest))

        def queued():
            with self.engine.connect() as conn:
                return [ledger.read_record(conn, "snapshot", sid) for sid in conn.scalars(select(ledger.jobs.c.snapshot_id))]
        event = self.post("/events", self.observation)
        self.assertEqual({s["scenario_id"]: s["event_id"] for s in queued()},
                         {source_id: event["id"], other: event["id"], vessel_only: None})
        original = self.snapshot(event["known_at"])
        run = self.planning_run(original)
        self.post("/decisions", {"planning_run_id": run["id"], "strategy": "critical", "reason": "Проверка общей брони"})
        changed = [s for s in queued() if s["scenario_id"] == other and any(r["bookings"] for r in s["after_input"]["fleet"]
                   if any(b["shipment_id"].startswith("decision-") for b in r["bookings"]))]
        self.assertEqual(len(changed), 1)
        other_run = self.planning_run(changed[0])
        result = other_run["preview"]["after"]
        self.assertEqual(result["baseline"]["delivered_kg"], 0)
        self.assertFalse(any(p["moves"] for p in result["plans"]))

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


    def test_paid_expenses_are_versioned_and_belong_to_one_decision(self):
        import json
        import shutil

        from arcticflow.api import decisions
        from arcticflow.monitoring import carrier_ledger as ledger, seed

        observation = self.post("/events", self.observation)
        frozen = self.snapshot(observation["known_at"], observation["id"])
        run = self.planning_run(frozen)
        saved = self.post("/decisions", {
            "planning_run_id": run["id"], "strategy": "critical", "reason": "Проверка исторического исхода",
        })
        endpoint = BASE + "/decisions/" + saved["id"] + "/confirmed-costs"

        def costs(**params):
            return self.expect(self.client.get(endpoint, params=params, headers=self.auth))

        self.expect(self.client.get(endpoint), 401)
        original = costs()
        self.assertIsNone(original["confirmed_cost_rub"])
        self.assertEqual(original["documents"], [])

        source = ROOT / "data/synthetic"
        target = Path(self.enterContext(TemporaryDirectory()))
        for path in source.glob("*.json"):
            shutil.copyfile(path, target / path.name)
        outcome_file = target / "yana-food-v2.outcomes.json"
        evidence = json.loads(outcome_file.read_text())
        invoice = {
            "kind": "paid_expense", "decision_id": saved["id"],
            "document_id": "test-carrier:invoice-01", "source_ref": "Тестовый реестр платежей",
            "amount_rub": 176000, "paid_at": "2026-09-26T01:00:00Z", "known_at": "2026-09-27T00:00:00Z",
        }
        unrelated = invoice | {
            "document_id": "test-carrier:invoice-02", "decision_id": ledger.record_id("decision", "other"),
            "amount_rub": 50000,
        }

        def publish(documents):
            outcome_file.write_text(json.dumps([*evidence, *documents], ensure_ascii=False))
            seed.load(target / "catalog.json", self.engine)

        publish([invoice, invoice, unrelated])
        paid = costs(as_of=invoice["known_at"])
        self.assertEqual(paid["decision_id"], saved["id"])
        self.assertEqual(paid["confirmed_cost_rub"], 176000)
        self.assertEqual(paid["documents"], [invoice])
        self.assertIsNone(costs(as_of="2026-09-26T23:59:59Z")["confirmed_cost_rub"])
        self.assertEqual(costs(outcome_revision=original["outcome_revision"]), original)
        publish([invoice, unrelated])
        self.assertEqual(costs()["outcome_revision"], paid["outcome_revision"])

        publish([invoice | {"amount_rub": 178000}, unrelated])
        self.assertEqual(costs()["confirmed_cost_rub"], 178000)
        self.assertEqual(costs(outcome_revision=paid["outcome_revision"], as_of=invoice["known_at"]), paid)
        with self.assertRaisesRegex(ValueError, "Conflicting paid expense"):
            publish([invoice, invoice | {"decision_id": unrelated["decision_id"]}])
        self.assertEqual(costs()["confirmed_cost_rub"], 178000)

        with patch.object(decisions, "engine", self.engine):
            historical = self.expect(self.client.get("/api/v1/scenarios/yana-food-v2/evaluation", params={
                "as_of": observation["known_at"], "point": "ust-kuyga", "cargo": "food", "snapshot_id": frozen["id"],
            }))
        self.assertEqual(historical["outcome_revision"], costs()["outcome_revision"])
        self.assertFalse(any(row["kind"] == "paid_expense" for row in historical["later"]))
        self.assertEqual(self.planning_run(frozen), run)

    def test_chokurdakh_rss_boundary_and_replay_of_preexisting_decision(self):
        import json
        import shutil
        from arcticflow.api import decisions
        from arcticflow.monitoring import reproduce, seed

        self.enterContext(patch.object(decisions, "engine", self.engine))
        self.enterContext(patch.object(reproduce, "engine", self.engine))
        scenario = "demo-indigirka-coal-v1"
        cutoff = "2026-09-22T00:00:00Z"
        endpoint = f"/api/v1/scenarios/{scenario}/evaluation"

        def evaluation(as_of, **extra):
            return self.expect(self.client.get(endpoint, params={
                "as_of": as_of, "point": "chokurdakh", "cargo": "coal", **extra,
            }))

        source = ROOT / "data/synthetic"
        old = Path(self.enterContext(TemporaryDirectory()))
        for path in source.glob("*.json"):
            shutil.copyfile(path, old / path.name)
        file = old / f"{scenario}.outcomes.json"
        records = json.loads(file.read_bytes())
        file.write_text(json.dumps([r for r in records if r["kind"] != "station_ice_case"]))
        seed.load(old / "catalog.json", self.engine)
        old_revision = evaluation(cutoff)["outcome_revision"]
        frozen = self.post("/snapshots", {"scenario_id": scenario, "as_of": cutoff, "point": "belaya-gora", "cargo": "coal"})
        run = self.planning_run(frozen)
        decision = self.post("/decisions", {"planning_run_id": run["id"], "strategy": "critical", "reason": "Сентябрьское решение"})
        seed.load(source / "catalog.json", self.engine)

        for at in (cutoff, "2026-10-09T02:31:50Z"):
            result = evaluation(at)
            check, = result["ice_checks"]
            self.assertEqual((check["forecast"]["issue_id"], check["forecast"]["station"]), ("5829357", "Чокурдах"))
            self.assertEqual(check["forecast"]["known_at"], "2026-09-21T00:00:00Z")
            self.assertIsNone(check["report"])
            self.assertIsNone(check["reported_inside_window"])
            self.assertNotIn("ykuthydromet.ru/docs/obzor", json.dumps(result))
        result = evaluation("2026-10-09T02:31:51Z")
        check, = result["ice_checks"]
        self.assertTrue(check["reported_inside_window"])
        self.assertEqual(check["report"]["report_date"], "2026-10-09")
        self.assertEqual(check["report"]["published_at"], "2026-10-09T02:31:51Z")
        self.assertIsNone(check["report"]["occurred_at"])
        self.assertNotEqual(result["outcome_revision"], old_revision)
        self.assertFalse(evaluation("2026-10-09T02:31:51Z", outcome_revision=old_revision).get("ice_checks"))
        self.assertEqual(self.expect(self.client.get(BASE + "/snapshots/" + frozen["id"], headers=self.auth)), frozen)
        self.assertEqual(self.expect(self.client.get(BASE + "/decisions/" + decision["id"], headers=self.auth)), decision)
        self.assertEqual(self.planning_run(frozen), run)
        reproduce.reproduce(run["id"])


if __name__ == "__main__":
    unittest.main()

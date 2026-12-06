import json
import os
import unittest
from contextlib import ExitStack
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from contracts.decision import Bundle
from forecast.hydrometeo import HydroArchive, hydrometeo_view

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data/processed/hydrometeo-v1.json"
EARLY = datetime(2026, 9, 22, tzinfo=UTC)
REVISION = "a" * 64


def load_bundle(scenario):
    return Bundle.model_validate_json(
        (ROOT / f"data/synthetic/{scenario}.json").read_bytes()
    )


class HydrometeoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = HydroArchive.model_validate_json(
            ARCHIVE.read_bytes()
        )

    def setUp(self):
        self.yana = load_bundle("yana-food-v2")

    def test_decision_excludes_retrospective_values_and_unissued_advisories(self):
        view = hydrometeo_view(self.yana, REVISION, EARLY, None)
        self.assertIn("1399", view.segment)
        self.assertEqual(view.revision, REVISION)
        self.assertIsNone(view.research)
        self.assertIsNone(view.weather_forecast)
        self.assertIsNone(view.discharge_m3s)
        self.assertIsNone(view.ice_probability)
        self.assertEqual(len(view.ice_advisories), 2)
        self.assertTrue(all(not item.same_segment for item in view.ice_advisories))

        forecast = next(
            item
            for item in self.yana.evidence
            if item.measure == "Первые плавучие формы льда"
        )
        forecast.issued_at = EARLY + timedelta(days=1)
        self.assertEqual(
            len(hydrometeo_view(self.yana, REVISION, EARLY, None).ice_advisories), 1
        )
        self.assertEqual(
            hydrometeo_view(
                self.yana,
                REVISION,
                datetime(2026, 10, 20, tzinfo=UTC),
                None,
            ).ice_advisories,
            [],
        )

    def test_research_respects_basin_calendar_window_and_release_boundaries(self):
        research = hydrometeo_view(
            self.yana, REVISION, EARLY, None, self.archive
        ).research
        self.assertIsNotNone(research)
        self.assertEqual(research.archive_id, self.archive.id)
        self.assertEqual(research.discharge.station_code, "3861")
        self.assertEqual(research.discharge.recent_values[-1].value_m3s, 3.74)
        self.assertEqual(research.discharge.recent_values[-1].flag, "P")
        self.assertEqual(len(research.weather.days), 7)
        self.assertEqual(research.weather.days[-1].day, date(2026, 9, 21))
        self.assertFalse(research.discharge_available_at_cutoff)
        self.assertFalse(research.weather_available_at_cutoff)

        release = research.discharge.source.available_at
        just_before = hydrometeo_view(
            self.yana, REVISION, release - timedelta(microseconds=1), None, self.archive
        ).research
        at_release = hydrometeo_view(
            self.yana, REVISION, release, None, self.archive
        ).research
        self.assertFalse(just_before.discharge_available_at_cutoff)
        self.assertTrue(at_release.discharge_available_at_cutoff)
        self.assertEqual(at_release.weather.days, [])
        self.assertTrue(
            hydrometeo_view(
                self.yana,
                REVISION,
                research.weather.source.available_at,
                None,
                self.archive,
            ).research.weather_available_at_cutoff
        )

        other = hydrometeo_view(
            load_bundle("demo-indigirka-coal-v1"), REVISION, EARLY, None, self.archive
        ).research
        self.assertEqual(other.discharge.station_code, "3489")
        self.assertNotEqual(other.weather.longitude, research.weather.longitude)

    def test_segments_match_exactly_and_require_known_bundle(self):
        with self.assertRaisesRegex(ValueError, "unknown_waterway_segment"):
            hydrometeo_view(self.yana, REVISION, EARLY, "demo-main-channel")
        with self.assertRaisesRegex(ValueError, "scenario_not_yet_available"):
            hydrometeo_view(
                self.yana, REVISION, self.yana.known_at - timedelta(seconds=1), None
            )

    def test_import_preserves_observations_and_v1_metadata_without_model_results(self):
        from scripts.import_hydrometeo import BASINS, discharge_summary

        hydro = Path(self.enterContext(TemporaryDirectory()))
        path = hydro / "originals/arcticgro/Yana_Yubileinaya.csv"
        path.parent.mkdir(parents=True)
        path.write_text(
            "date,station_code,discharge_m3s,flag\n"
            "2025-01-03,3861,4.5,P\n"
            "2025-01-01,3861,0,A\n"
            "2025-01-02,3861,NA,A\n"
            "2025-01-04,3861,5,X\n",
            encoding="utf-8",
        )
        summary = discharge_summary(hydro, BASINS["yana-food-v2"], {
            "doi_url": "https://example.com/discharge",
            "created": "2026-11-04T17:21:49Z",
        })
        self.assertEqual(summary["days"], 2)
        self.assertEqual(summary["approved_days"], 1)
        self.assertEqual(summary["recent_values"], [
            {"day": "2025-01-01", "value_m3s": 0.0, "flag": "A"},
            {"day": "2025-01-03", "value_m3s": 4.5, "flag": "P"},
        ])
        self.assertEqual(summary["source"]["source_ref"], "https://example.com/discharge")
        self.assertEqual(summary["source"]["available_at"], "2026-11-04T17:21:49Z")
        self.assertEqual(summary["source"]["license"], "CC BY 4.0")
        self.assertEqual(list(summary.get("train_years", ())), [1978, 1991])
        self.assertEqual(list(summary.get("test_years", ())), [1992, 1999])
        self.assertEqual(summary.get("benchmark"), [])


class ResearchArchiveIsolationTests(unittest.TestCase):
    def test_retrospective_api_preserves_v1_schema_and_validates_the_older_digest(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": str(directory / "archive.sqlite3"),
        }))
        from arcticflow.api import decisions, main
        from arcticflow.monitoring import carrier_ledger, seed

        archive_content = ARCHIVE.read_bytes()
        archive = json.loads(archive_content)
        old_archive = json.loads(archive_content)
        del old_archive["id"]
        splits = {
            "yana-food-v2": ([1978, 1991], [1992, 1999]),
            "demo-indigirka-coal-v1": ([1993, 2017], [2018, 2021]),
        }
        for scenario_id, (training, testing) in splits.items():
            old_archive["basins"][scenario_id]["discharge"].update({
                "train_years": training,
                "test_years": testing,
                "benchmark": [{
                    "horizon_days": 3,
                    "train_pairs": 10,
                    "test_pairs": 2,
                    "test_seasons": [testing[0]],
                    "ridge_mae_m3s": 1.0,
                    "persistence_mae_m3s": 2.0,
                    "ridge_rmse_m3s": 1.5,
                    "persistence_rmse_m3s": 2.5,
                }],
            })
        content = json.dumps(old_archive, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        old_archive["id"] = sha256(content.encode()).hexdigest()
        old_path = directory / "historical.json"
        old_path.write_text(json.dumps(old_archive), encoding="utf-8")
        tampered_path = directory / "tampered.json"
        tampered_path.write_text(json.dumps(old_archive | {"id": archive["id"]}), encoding="utf-8")

        isolated_engine = create_engine(f"sqlite+pysqlite:///{directory / 'scenario-releases.sqlite3'}")
        self.addCleanup(isolated_engine.dispose)
        self.enterContext(patch.object(decisions, "engine", isolated_engine))
        carrier_ledger.records.metadata.create_all(isolated_engine)
        seed.load(ROOT / "data/synthetic/catalog.json", isolated_engine)
        with TestClient(main.app) as client:
            schemas = self.expect(client.get("/api/openapi.json"))["components"]["schemas"]
            discharge = schemas["DischargeArchive"]
            fields = {"train_years", "test_years", "benchmark"}
            self.assertTrue(fields <= set(discharge["required"]))
            self.assertEqual(discharge["properties"]["benchmark"]["items"]["$ref"], "#/components/schemas/DischargeMetric")
            for scenario_id, (training, testing) in splits.items():
                with self.subTest(scenario=scenario_id):
                    url = f"/api/v1/scenarios/{scenario_id}/hydrometeo"
                    params = {"as_of": EARLY.isoformat(), "retrospective": True}
                    with patch.dict(os.environ, {"ARCTICFLOW_HYDROMETEO_PATH": str(ARCHIVE)}):
                        current = self.expect(client.get(url, params=params))["research"]
                    with patch.dict(os.environ, {"ARCTICFLOW_HYDROMETEO_PATH": str(old_path)}):
                        legacy = self.expect(client.get(url, params=params))["research"]
                    with patch.dict(os.environ, {"ARCTICFLOW_HYDROMETEO_PATH": str(tampered_path)}):
                        self.assertEqual(
                            self.expect(client.get(url, params=params), 503)["detail"],
                            "hydrometeo_archive_unavailable",
                        )
                    self.assertEqual(current["archive_id"], archive["id"])
                    self.assertEqual(legacy["archive_id"], old_archive["id"])
                    self.assertEqual(current, legacy | {"archive_id": archive["id"]})
                    self.assertEqual(archive["basins"][scenario_id]["discharge"]["benchmark"], [])
                    self.assertEqual(legacy["discharge"]["benchmark"], [])
                    self.assertEqual(legacy["discharge"]["train_years"], training)
                    self.assertEqual(legacy["discharge"]["test_years"], testing)
                    self.assertTrue(legacy["discharge"]["recent_values"])

    def test_october_weather_keeps_scenario_provenance_in_live_and_pinned_views(self):
        from arcticflow.api import carrier, decisions, hydrometeo, main
        from arcticflow.monitoring import carrier_ledger, seed

        directory = Path(self.enterContext(TemporaryDirectory()))
        engine = create_engine(f"sqlite+pysqlite:///{directory / 'seasonal.sqlite3'}")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_PILOT_TOKEN": "seasonal-weather-test",
            "ARCTICFLOW_PILOT_ACTOR": "seasonal-weather-dispatcher",
        }))
        for module in (carrier, decisions, hydrometeo):
            self.enterContext(patch.object(module, "engine", engine))
        carrier_ledger.records.metadata.create_all(engine)
        seed.load(ROOT / "data/synthetic/catalog.json", engine)
        scenario_id = "october-indigirka-v1"
        url = f"/api/v1/scenarios/{scenario_id}/hydrometeo"
        release_at = "2026-10-03T00:00:00Z"
        auth = {"Authorization": "Bearer seasonal-weather-test"}
        with TestClient(main.app) as client:
            for as_of in ("2026-10-02T23:59:59Z", release_at):
                request = {"scenario_id": scenario_id, "as_of": as_of}
                snapshot = self.expect(client.post("/api/v1/carrier/snapshots", json=request, headers=auth))
                live = self.expect(client.get(url, params={"as_of": as_of}))
                pinned = self.expect(client.get(url, params={"as_of": as_of, "snapshot_id": snapshot["id"]}))
                for view in (live, pinned):
                    if as_of != release_at:
                        self.assertIsNone(view["weather_forecast"])
                        self.assertEqual(view["ice_weather_scenarios"], [])
                        continue
                    forecast = view["weather_forecast"]
                    self.assertEqual(forecast["measure"], "Учебное погодное условие")
                    self.assertEqual(forecast["known_at"], release_at)
                    self.assertEqual(forecast["period"]["start"], release_at)
                    self.assertIn("OCT-WX-1", forecast["source_ref"])
                    self.assertNotIn("GEFS", forecast["value"])
                    self.assertNotIn("NOAA", forecast["quality"])
                    conditions = view["ice_weather_scenarios"]
                    self.assertEqual({row["weather_lead_hours"] for row in conditions}, {24, 48, 72})
                    self.assertEqual({row["weather_release_id"] for row in conditions}, {"OCT-WX-1"})
                    self.assertTrue(all(row["air_temp_min_c"] is None for row in conditions))

    def test_worker_and_operating_api_do_not_depend_on_research_archive(self):
        directory = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": str(directory / "default.sqlite3"),
        }))
        from arcticflow.api import carrier, decisions, hydrometeo, main
        from arcticflow.monitoring import carrier_ledger, seed
        from arcticflow.monitoring.planning_worker import work_once

        with TestClient(main.app) as client:
            archive = ARCHIVE
            missing_archive = directory / archive.name
            scenarios = ("yana-food-v2", "demo-indigirka-coal-v1")
            outputs = []
            for index, archive_path in enumerate((archive, missing_archive)):
                with ExitStack() as stack:
                    engine = create_engine(f"sqlite+pysqlite:///{directory / f'carrier-{index}.sqlite3'}")
                    stack.callback(engine.dispose)
                    stack.enter_context(patch.dict(os.environ, {
                        "ARCTICFLOW_HYDROMETEO_PATH": str(archive_path),
                        "ARCTICFLOW_PILOT_TOKEN": "isolated-research-test-key",
                        "ARCTICFLOW_PILOT_ACTOR": "research-test-operator",
                    }))
                    for module in (carrier, decisions, hydrometeo):
                        stack.enter_context(patch.object(module, "engine", engine))
                    carrier_ledger.records.metadata.create_all(engine)
                    seed.load(ROOT / "data/synthetic/catalog.json", engine)
                    auth = {"Authorization": "Bearer isolated-research-test-key"}
                    results = {}
                    for scenario_id in scenarios:
                        with self.subTest(scenario=scenario_id, archive=archive_path):
                            operation = {"scenario_id": scenario_id, "as_of": EARLY.isoformat()}
                            snapshot = self.expect(client.post(
                                "/api/v1/carrier/snapshots", json=operation, headers=auth,
                            ))
                            job = self.expect(client.post(
                                "/api/v1/carrier/jobs", json={"snapshot_id": snapshot["id"]}, headers=auth,
                            ))
                            self.assertEqual(job["status"], "queued")
                            work_once(engine, job["id"])
                            run = self.expect(client.get(
                                f"/api/v1/carrier/planning-runs/{job['id']}", headers=auth,
                            ))
                            url = f"/api/v1/scenarios/{scenario_id}/hydrometeo"
                            params = {"as_of": operation["as_of"], "snapshot_id": snapshot["id"]}
                            operating = self.expect(client.get(url, params=params))
                            self.assertIsNone(operating["research"])
                            self.assertIsNone(operating["discharge_m3s"])
                            self.assertIsNotNone(operating["weather_forecast"])
                            historical = self.expect(client.get(url, params=params | {"historical": True}))
                            self.assertIsNone(historical["research"])
                            self.assertTrue(historical["waterway_outcomes"])
                            self.assertEqual(operating["waterway_outcomes"], [])
                            self.assertEqual(
                                historical | {"waterway_outcomes": []}, operating,
                            )
                            if scenario_id == "yana-food-v2":
                                self.assertTrue(any(
                                    row["measure"] == "measured_depth" and row["value"] == 135
                                    for row in historical["waterway_outcomes"]
                                ))
                            else:
                                evaluation_url = f"/api/v1/scenarios/{scenario_id}/evaluation"
                                filters = {"point": "chokurdakh", "cargo": "coal"}
                                evaluation = self.expect(client.get(
                                    evaluation_url, params=params | filters,
                                ))
                                self.assertIsNone(evaluation["ice_checks"][0]["report"])
                                for second in ("50", "51"):
                                    at = f"2026-10-09T02:31:{second}Z"
                                    evaluation = self.expect(client.get(
                                        evaluation_url, params=filters | {"as_of": at},
                                    ))
                                    check = evaluation["ice_checks"][0]
                                    if second == "50":
                                        self.assertIsNone(check["report"])
                                    else:
                                        self.assertEqual(check["report"]["published_at"], at)
                                        self.assertIsNone(check["report"]["occurred_at"])
                                        self.assertTrue(check["reported_inside_window"])
                            research = client.get(url, params=params | {"retrospective": True})
                            if archive_path == archive:
                                observed = self.expect(research)["research"]["discharge"]
                                self.assertTrue(observed["recent_values"])
                            else:
                                self.assertEqual(self.expect(research, 503)["detail"], "hydrometeo_archive_unavailable")
                            results[scenario_id] = (snapshot, run, operating, historical)
                    outputs.append(results)
            self.assertEqual(outputs[0], outputs[1])

    def expect(self, response, status=200):
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

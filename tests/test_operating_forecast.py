"""Archived release boundaries and reproducible controlled carrier comparisons."""

from datetime import date, datetime, timedelta
import json
from pathlib import Path
import unittest

from contracts.decision import Bundle, Period
from contracts.event_replan import ReachDepthEvent
from forecast.hydrometeo import hydrometeo_view
from forecast.operating import build_operating_scenarios, read_operating_archive, select_weather, water_conditions
from forecast.waterway import waterway_evidence, waterway_outcomes
from logistics.routing.event_constraints import assess_path
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import prepare_carrier_case

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/synthetic"
GEFS = ROOT / "data/processed/gefs-operating-v1.json"
BEFORE = "gefs-2026092118"
AFTER = "gefs-2026092200"


def load_bundle(scenario):
    data = json.loads((DATA / f"{scenario}.json").read_bytes())
    allocation = DATA / f"{scenario}.allocation.json"
    if allocation.exists():
        data["allocation"] = json.loads(allocation.read_bytes())
    return Bundle.model_validate(data)


def utc(value):
    return datetime.fromisoformat(f"2026-09-22T{value}Z")


class OperatingForecastTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = read_operating_archive(GEFS)
        cls.yana = load_bundle("yana-food-v2")
        cls.case = prepare_carrier_case(cls.yana, DATA)

    def test_replacing_prepared_weather_is_visible_without_restarting(self):
        from os import utime
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as work:
            path = Path(work) / "gefs.json"
            changed = Path(work) / "next.json"
            original = GEFS.read_text()
            path.write_text(original)
            first = read_operating_archive(path)["records"][0]["regions"]["yana"]["wind_10m_max_m_s"]
            marker = f'"wind_10m_max_m_s": {first}'
            replacement = "7." + str(first).partition(".")[2]
            changed.write_text(original.replace(marker, f'"wind_10m_max_m_s": {replacement}', 1))
            old = path.stat()
            utime(changed, ns=(old.st_atime_ns, old.st_mtime_ns))
            changed.replace(path)
            updated = read_operating_archive(path)["records"][0]["regions"]["yana"]["wind_10m_max_m_s"]
            self.assertEqual(updated, float(replacement))
            self.assertNotEqual(first, updated)

    def test_new_manifest_uses_its_configured_region_and_sounding_ends_on_its_reach(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from arcticflow.monitoring.carrier_replay import DEMO_OBSERVATION, input_pair, replay_observation

        bundle = self.yana.model_copy(deep=True)
        bundle.id = "new-manifest-same-reach"
        reserve = next(path for path in bundle.shipment.alternatives if path.id == "yana-reserve")
        reach_end = reserve.legs[0].end
        extra_leg = reserve.legs[0].model_copy(update={
            "segment": "Другой участок",
            "start": reach_end,
            "end": reach_end + timedelta(hours=5),
        })
        reserve.legs.append(extra_leg)
        with TemporaryDirectory() as work:
            carrier = Path(work) / "carrier"
            carrier.mkdir()
            region = "yana-local-grid"
            spec = json.loads((DATA / "carrier/yana-food-v2.json").read_bytes())
            spec.update(scenario_id=bundle.id, basin="yana", weather_region=region)
            (carrier / f"{bundle.id}.json").write_text(json.dumps(spec))
            prepared = json.loads(GEFS.read_bytes())
            for row in prepared["records"]:
                row["regions"][region] = row["regions"].pop("yana")
            file = Path(work) / "gefs.json"
            file.write_text(json.dumps(prepared))
            with (
                patch("logistics.routing.event_replan_fixture._data_dir", return_value=Path(work)),
                patch.dict("os.environ", {"ARCTICFLOW_GEFS_PATH": str(file)}),
            ):
                case = prepare_carrier_case(bundle)
                self.assertEqual(case.weather_region, region)
                observation = replay_observation(DEMO_OBSERVATION)
                _, changed = input_pair(bundle, observation.known_at, observation, [])
        self.assertEqual(changed.versions["weather_region"], region)
        self.assertEqual({row.weather_release_id for row in changed.scenarios}, {BEFORE})
        self.assertTrue(any(row.segment == "Другой участок" and row.wind_m_s is not None
                            for scenario in changed.scenarios for row in scenario.conditions))
        self.assertEqual(changed.events[-1].validity.end, reach_end)

    def test_hydrometeo_preserves_pinned_release_after_archive_replacement(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine
        work = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"ARCTICFLOW_SQLITE_PATH": str(work / "data.sqlite3")}))
        from arcticflow.api import carrier, decisions, hydrometeo
        from arcticflow.monitoring import carrier_ledger, seed
        from arcticflow.monitoring.carrier_replay import SnapshotRequest

        engine = create_engine(f"sqlite+pysqlite:///{work / 'data.sqlite3'}")
        self.addCleanup(engine.dispose)
        carrier_ledger.records.metadata.create_all(engine)
        seed.load(DATA / "catalog.json", engine)
        app = FastAPI()
        app.include_router(hydrometeo.router)
        client = self.enterContext(TestClient(app))
        prepared = work / "gefs.json"
        prepared.write_bytes(GEFS.read_bytes())
        self.enterContext(patch.dict("os.environ", {"ARCTICFLOW_GEFS_PATH": str(prepared)}))
        self.enterContext(patch.object(decisions, "engine", engine))
        self.enterContext(patch.object(hydrometeo, "engine", engine))
        cutoff = utc("03:30:00")
        with engine.begin() as connection:
            snapshot = carrier.freeze(connection, SnapshotRequest(as_of=cutoff, scenario_id=self.yana.id), "test")
        url = f"/api/v1/scenarios/{self.yana.id}/hydrometeo"
        early = {"as_of": cutoff.isoformat(), "revision": snapshot.source_revision}
        first = client.get(url, params=early)
        self.assertEqual(first.status_code, 200)
        expected = first.json()
        self.assertEqual(len(expected["ice_weather_scenarios"]), 9)
        updated = json.loads(GEFS.read_bytes())
        updated["records"] = [row for row in updated["records"] if row["release_id"] != BEFORE]
        prepared.write_text(json.dumps(updated))
        live = client.get(url, params=early)
        self.assertEqual(live.status_code, 200)
        self.assertNotEqual(live.json()["weather_forecast"], expected["weather_forecast"])
        pinned = early | {"snapshot_id": snapshot.id}
        original = client.get(url, params=pinned)
        self.assertEqual(original.status_code, 200)
        self.assertEqual(original.content, first.content)
        self.assertEqual(client.get(url, params=pinned | {"as_of": utc("05:00:00").isoformat()}).status_code, 409)
        self.assertEqual(client.get(url, params=pinned | {"revision": "b" * 64}).status_code, 409)
        other = "/api/v1/scenarios/demo-indigirka-coal-v1/hydrometeo"
        self.assertEqual(client.get(other, params=pinned).status_code, 404)

    def test_midnight_cutoffs_use_one_complete_release(self):
        for day in range(17, 25):
            cutoff = datetime.fromisoformat(f"2026-09-{day}T00:00:00Z")
            rows = select_weather(self.archive, cutoff)
            with self.subTest(day=day):
                self.assertEqual(len(rows), 15)
                self.assertEqual({row["release_id"] for row in rows}, {f"gefs-202609{day - 1}18"})
                self.assertTrue(all(datetime.fromisoformat(row["known_at"]) <= cutoff for row in rows))

        afternoon = [row for row in self.archive["records"] if row["release_id"] == AFTER]
        self.assertEqual(min(row["known_at"] for row in afternoon), "2026-09-22T03:47:26Z")
        completed = max(row["known_at"] for row in afternoon)
        self.assertEqual(completed, "2026-09-22T04:37:38Z")
        self.assertEqual(select_weather(self.archive, utc("04:37:37"))[0]["release_id"], BEFORE)
        self.assertEqual(select_weather(self.archive, utc("04:37:38"))[0]["release_id"], AFTER)

    def input_for(self, as_of, depth_cm, release):
        segment = self.case.trips[0].path.legs[0].segment
        selected = dict(
            self.archive,
            records=[row for row in self.archive["records"] if row["release_id"] == release],
        )
        scenarios = build_operating_scenarios(
            self.yana, as_of, selected, dispatch_wind_limits=self.case.dispatch_wind_limits,
        )
        evidence = ReachDepthEvent(
            event_id="controlled-experiment",
            segment=segment,
            measured_at=as_of, known_at=as_of,
            validity=Period(start=as_of, end=utc("23:00:00").replace(day=24)),
            depth_cm=depth_cm, source_ref="Учебный промер по одному участку",
        )
        return self.case.make_input(as_of=as_of, revision="controlled-replay", events=[evidence], scenarios=scenarios)

    def test_changing_only_the_sounding_reduces_delivery_and_increases_expected_cost(self):
        example = json.loads((ROOT / "data/fixtures/yana-carrier-104.json").read_bytes())
        cutoff = datetime.fromisoformat(example["as_of"])
        old, new = (self.input_for(cutoff, depth, example["weather_release_id"]) for depth in (135, example["depth_cm"]))
        self.assertEqual(old.model_dump(exclude={"events"}), new.model_dump(exclude={"events"}))
        self.assertEqual(
            old.events[0].model_dump(exclude={"depth_cm"}),
            new.events[0].model_dump(exclude={"depth_cm"}),
        )
        before = solve_event_replan(old).plans[0]
        self.assertEqual([(m.path_id, m.kg) for m in before.moves], [("yana-shared-voyage", 9000)])
        self.assertEqual({s.weather_release_id for s in new.scenarios}, {example["weather_release_id"]})
        plan = next(p for p in solve_event_replan(new).plans if p.strategy == example["plan"]["strategy"])
        self.assertEqual(plan.model_dump(mode="json", include=set(example["plan"])), example["plan"])
        self.assertEqual({m.path_id: m.kg for m in plan.moves}, {"yana-shared-voyage": 4000, "yana-reserve": 4000})
        self.assertLess(before.acceptance_at, plan.acceptance_at)

    def test_changing_only_available_weather_release_removes_reserve_voyage(self):
        cutoff = utc("05:00:00")
        old, new = (self.input_for(cutoff, 135, release) for release in (BEFORE, AFTER))
        self.assertEqual(old.model_dump(exclude={"scenarios"}), new.model_dump(exclude={"scenarios"}))
        old_result, new_result = solve_event_replan(old), solve_event_replan(new)
        self.assertEqual((old_result.plans[0].delivered_kg, old_result.plans[0].direct_cost_rub), (4000, 68_000))
        self.assertEqual((new_result.status, new_result.baseline.remaining_kg), ("closed", 15_000))
        reserve = next(trip for trip in new_result.trips if trip.path_id == "yana-reserve")
        wind = next(limit for limit in reserve.leg_limits if limit.limit_kind == "wind" and limit.max_kg == 0)
        self.assertIn("10.1 м/с при учебном пределе 8.0 м/с", wind.reason)
        self.assertIn("gefs.20260922/00", wind.source_ref)
        self.assertLessEqual(wind.known_at, cutoff)

    def test_missing_gefs_keeps_mandatory_wind_check(self):
        data = self.input_for(utc("03:30:00"), 104, "unavailable-release")
        self.assertIsNone(data.scenarios[0].weather_release_id)
        result = solve_event_replan(data)
        self.assertEqual(result.status, "conditional")
        self.assertFalse(result.plans)
        for trip in result.trips:
            self.assertTrue(any(limit.limit_kind == "wind" and limit.status == "unknown"
                                for limit in trip.leg_limits))

    def test_wind_evidence_uses_the_source_of_the_limiting_sample(self):
        old = self.input_for(utc("03:30:00"), 104, BEFORE)
        result = solve_event_replan(old)
        reserve = next(trip for trip in result.trips if trip.path_id == "yana-reserve")
        limits = [limit for limit in reserve.leg_limits if limit.limit_kind == "wind"]
        self.assertTrue(limits)
        self.assertTrue(all(limit.source_ref.endswith("f048") for limit in limits))

    def test_weather_coverage_starts_at_the_first_sample(self):
        data = self.input_for(utc("05:00:00"), 135, AFTER)
        first = datetime.fromisoformat("2026-09-22T06:00:00Z")
        control = next(row for row in data.scenarios if row.use_for_dispatch)
        intervals = [row.validity for row in control.conditions if row.wind_m_s is not None]
        self.assertEqual(min(interval.start for interval in intervals), first)

    def test_operating_depth_applies_until_its_actual_horizon(self):
        from arcticflow.monitoring.carrier_replay import DEMO_OBSERVATION, input_pair, replay_observation

        bundle = self.yana.model_copy(deep=True)
        start = datetime.fromisoformat("2026-09-28T13:00:00Z")
        horizon = start + timedelta(hours=1)
        end = start + timedelta(hours=12)
        for demand in bundle.allocation.demands:
            leg = demand.shipment.baseline.legs[0]
            leg.start, leg.end = start, end
        observation = replay_observation(DEMO_OBSERVATION)
        _, changed = input_pair(bundle, observation.known_at, observation, [])
        dispatch = next(scenario for scenario in changed.scenarios if scenario.use_for_dispatch)
        shared = next(trip for trip in changed.trips if trip.path.id == "yana-shared-voyage")
        resources = {resource.id: resource for resource in changed.fleet}
        limits = assess_path(changed, shared, resources, dispatch)
        depth_limits = [limit for limit in limits.limits if limit.limit_kind == "depth"]
        self.assertEqual([(limit.start, limit.end, limit.depth_cm, limit.status) for limit in depth_limits], [
            (start, horizon, 80, "forecast"), (horizon, end, 104, "observed"),
        ])
        self.assertEqual(limits.max_kg, 0)

    def test_passport_depth_does_not_override_a_deeper_sounding_in_gefs_scenarios(self):
        from arcticflow.monitoring.carrier_replay import input_pair

        bundle = load_bundle("demo-indigirka-coal-v1")
        cutoff = utc("00:00:00")
        _, baseline = input_pair(bundle, cutoff, None, [])
        direct = baseline.trips[0]
        leg = direct.path.legs[0]
        manual = ReachDepthEvent(event_id="new-sounding", segment=leg.segment, validity=Period(start=leg.start, end=leg.end),
                                 measured_at=cutoff, known_at=cutoff, source_ref="Глубже учебного паспорта", depth_cm=200)
        # 180 cm of draft plus 20 cm reserve requires the entire newly measured depth.
        direct = direct.model_copy(update={"empty_draft_cm": 180, "full_draft_cm": 180})
        data = baseline.model_copy(update={"trips": [direct, *baseline.trips[1:]], "events": [manual]})
        resources = {resource.id: resource for resource in data.fleet}
        for scenario in data.scenarios:
            with self.subTest(scenario=scenario.scenario_id):
                assessed = assess_path(data, direct, resources, scenario)
                limit = next(row for row in assessed.limits if row.limit_kind == "depth")
                self.assertEqual((limit.depth_cm, limit.source_ref, limit.status), (200, manual.source_ref, "observed"))
                self.assertFalse(assessed.blocked)
        chosen = solve_event_replan(data).plans[0]
        self.assertEqual((chosen.delivered_kg, chosen.shortfall_cost_rub), (90_000, 0))

    def test_water_depth_and_station_level_have_horizons_1_3_and_5_by_local_date(self):
        for scenario_id, segment, field in (
            ("yana-food-v2", self.case.trips[0].path.legs[0].segment, "depth_cm"),
            ("demo-indigirka-coal-v1", "Индигирка · гидропост Белая Гора", "level_cm"),
        ):
            bundle = load_bundle(scenario_id)
            with self.subTest(scenario=scenario_id):
                values = [row for row in water_conditions(bundle, utc("00:00:00"))
                          if row.segment == segment and getattr(row, field) is not None]
                self.assertEqual(len(values), 7)
                origins = values[0].validity.start
                self.assertTrue(all(
                    origins + timedelta(days=lead - 1) in {row.validity.start for row in values}
                    for lead in (1, 3, 5)
                ))
                self.assertEqual(origins.date(), date(2026, 9, 21))
                self.assertTrue(all(row.known_at <= utc("00:00:00") and row.source_ref for row in values))

    def test_late_labels_are_excluded_from_early_depth(self):
        cutoff = utc("00:00:00")
        baseline = build_operating_scenarios(self.yana, cutoff, self.archive)
        updated = self.yana.model_copy(deep=True)
        for series in updated.hydro:
            for reading in series.readings:
                if reading.known_at > cutoff:
                    reading.depth_cm = 9999
        self.assertEqual(baseline, build_operating_scenarios(updated, cutoff, self.archive))

    def test_depth_forecast_changes_common_voyage_load_at_fixed_observed_depth(self):
        from arcticflow.monitoring.carrier_replay import input_pair

        cutoff = utc("03:30:00")
        altered = self.yana.model_copy(deep=True)
        current = max(
            (row for row in altered.hydro[0].readings if row.known_at <= cutoff),
            key=lambda row: row.day,
        )
        self.assertEqual((current.level_cm, current.depth_cm), (463, 160))
        current.level_cm = 300  # Controlled change to the stage predictor only.
        # The shared trip is on 23 September (+2 from the local sounding).
        # The separate +3 archive score must not be substituted for this date.
        from forecast.river import forecast
        day = date(2026, 9, 23)
        estimates = [forecast(b.hydro[0], cutoff).depths[day] for b in (self.yana, altered)]
        self.assertEqual([(p.value, p.lower) for p in estimates], [(155.2, 135.2), (128, 108)])
        _, original = input_pair(self.yana, cutoff, None, [])
        _, changed = input_pair(altered, cutoff, None, [])
        compared_fields = {"revision", "scenarios"}
        self.assertNotEqual(original.revision, changed.revision)
        self.assertEqual(
            original.model_dump(exclude=compared_fields),
            changed.model_dump(exclude=compared_fields),
        )
        self.assertTrue(original.events, "the route retains the required observed sounding")
        self.assertEqual(
            [{row.weather_release_id for row in data.scenarios} for data in (original, changed)],
            [{BEFORE}, {BEFORE}],
        )
        before, after = (solve_event_replan(data) for data in (original, changed))
        self.assertEqual((before.plans[0].delivered_kg, after.plans[0].delivered_kg), (9_000, 5_500))
        for plan, kg in ((before, 9_000), (after, 5_500)):
            self.assertEqual(
                [(move.path_id, move.kg) for move in plan.plans[0].moves],
                [("yana-shared-voyage", kg)],
            )
        baseline = next(trip for trip in before.trips if trip.path_id == "yana-shared-voyage")
        self.assertTrue(any(
            limit.limit_kind == "depth" and limit.status == "observed" and limit.depth_cm == 135
            for limit in baseline.leg_limits
        ))
        shared = next(trip for trip in after.trips if trip.path_id == "yana-shared-voyage")
        self.assertTrue(any(
            limit.limit_kind == "depth" and limit.status == "forecast" and limit.depth_cm == 108
            for limit in shared.leg_limits
        ))

    def test_indigirka_keeps_stage_and_training_depth_separate(self):
        bundle = load_bundle("demo-indigirka-coal-v1")
        cutoff = utc("00:00:00")
        operating = build_operating_scenarios(bundle, cutoff, self.archive)
        conditions = operating[0].conditions
        self.assertTrue(any("Белая Гора" in row.segment and row.level_cm is not None for row in conditions))
        self.assertTrue(all(row.depth_cm is None for row in conditions if row.level_cm is not None))
        unsurveyed = [row for row in conditions if row.segment == "demo-unsurveyed"]
        self.assertTrue(unsurveyed)
        self.assertTrue(all(row.depth_cm is None for row in unsurveyed))
        case = prepare_carrier_case(bundle, DATA)
        result = solve_event_replan(case.make_input(
            as_of=cutoff, revision="missing-sounding", receipts=bundle.receipts, scenarios=operating,
        ))
        self.assertEqual(next(row for row in result.trips if row.path_id == "unsurveyed").status, "conditional")

    def test_stable_ice_is_a_separate_issue_and_does_not_enter_the_early_cutoff(self):
        cutoff = datetime.fromisoformat("2026-09-25T00:00:00Z")
        prior = waterway_evidence("indigirka", cutoff - timedelta(seconds=1))
        self.assertFalse(any(row.measure == "stable_ice_onset" for row in prior))
        issue = next(row for row in waterway_evidence("indigirka", cutoff) if row.measure == "stable_ice_onset")
        self.assertEqual(issue.release_id, "mchs-20260924")
        self.assertEqual(issue.segment, "Белая Гора — Чокурдах")
        self.assertEqual(issue.value, "05–09.10")
        self.assertEqual(issue.publication_as_listed, "2026-09-24T14:23")
        self.assertIn("географической привязки", issue.restriction)

    def test_notice_keeps_listed_publication_and_unknown_expiry(self):
        cutoff = utc("00:00:00").replace(day=26)
        view = hydrometeo_view(self.yana, "test-revision", cutoff, None, operating_archive=self.archive)
        notice = next(row for row in view.waterway_evidence
                      if row.measure == "draft_restriction" and row.kind == "observation")
        self.assertEqual(notice.publication_as_listed, "2026-09-25T12:54:24")
        self.assertEqual(notice.known_at, cutoff)
        self.assertFalse(notice.validity_end_known)
        self.assertIsNone(notice.value)
        self.assertIn("без часового пояса", notice.availability_basis)
        late = waterway_outcomes("yana", datetime.fromisoformat("2026-10-20T00:00:00Z"))
        self.assertTrue(any(row.release_id == "albvvp-20261019" for row in late))

    def test_weather_and_official_observations_in_api_view(self):
        cutoff = utc("00:00:00")
        view = hydrometeo_view(self.yana, "test-revision", cutoff, None, operating_archive=self.archive)
        self.assertEqual(view.weather_forecast.value, "GEFS · 21.09 18:00 UTC")
        self.assertEqual({row.weather_lead_hours for row in view.ice_weather_scenarios}, {24, 48, 72})
        self.assertTrue(all(row.weather_release_id == BEFORE for row in view.ice_weather_scenarios))
        ice_bulletin = next(row for row in view.waterway_evidence if row.release_id == "mchs-20260921")
        self.assertEqual(ice_bulletin.publication_as_listed, "2026-09-21T14:31")
        self.assertEqual(ice_bulletin.known_at, cutoff)
        self.assertTrue(all(row.known_at <= cutoff for row in view.waterway_evidence))
        self.assertNotIn(135, [row.value for row in view.waterway_evidence if row.measure == "measured_depth"])
        self.assertTrue(any(
            row.measure == "measured_depth" and row.value == 135
            for row in waterway_outcomes("yana", cutoff)
        ))
        self.assertIsNone(view.ice_probability)
        self.assertIsNone(view.discharge_m3s)


if __name__ == "__main__":
    unittest.main()

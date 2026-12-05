import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from arcticflow.monitoring import seed
from arcticflow.monitoring.diagnostics import diagnose
from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Bundle


DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"
YANA = "yana-food-v2"
INDIGIRKA = "demo-indigirka-coal-v1"


class DiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        _, cls.packages = seed.load_packages(DATA / "catalog.json")

    def report(self, as_of, scenario=YANA):
        bundle = Bundle.model_validate(self.packages[scenario]["bundle"])
        moment = datetime.fromisoformat(as_of).astimezone(UTC)
        return diagnose(bundle, moment, bundle.shipment.point, bundle.shipment.cargo).model_dump(mode="json")

    def test_known_at_and_first_observed_signal(self):
        before = self.report("2026-09-20T23:59:59Z")
        self.assertIsNone(before["first_signal"])
        self.assertIsNone(before["current"]["shortfall_kg"])
        self.assertIsNone(before["current"]["deadline"])
        self.assertEqual([row["at"][:10] for row in before["days"][-4:]], [f"2026-09-{day}" for day in range(17, 21)])
        self.assertTrue(all(row["shortfall_kg"] is None and row["deadline"] is None for row in before["days"]))
        with self.assertRaises(ValueError):
            bundle = Bundle.model_validate(self.packages[YANA]["bundle"])
            snapshot(bundle, datetime.fromisoformat("2026-09-20T23:59:59Z"), "ust-kuyga", "food")
        replay = self.report("2026-09-24T00:00:00Z")
        self.assertEqual([row["at"][:10] for row in replay["days"]], [f"2026-09-{day}" for day in range(17, 25)])
        self.assertEqual([row["shortfall_kg"] for row in replay["days"]], [None] * 4 + [8000] * 4)
        self.assertEqual([row["gap_kg"] for row in replay["days"]], [None] * 4 + [0] * 4)
        first = replay["first_signal"]
        self.assertEqual(first["at"], "2026-09-21T00:00:00Z")
        self.assertEqual((first["hours_to_deadline"], first["hours_to_latest_start"], first["mobilization_kg"]), (86, 56, 4000))
        self.assertEqual(first["source_known_at"], first["at"])
        self.assertIn("20-09-2026", first["source_ref"])

    def test_delay_is_observed_at_input_availability_not_midnight(self):
        bundle = Bundle.model_validate_json((DATA / f"{YANA}.json").read_bytes())
        bundle.known_at = datetime(2026, 9, 21, 3, 17, tzinfo=UTC)
        actual = diagnose(bundle, datetime(2026, 9, 22, tzinfo=UTC), "ust-kuyga", "food")
        self.assertEqual(actual.first_signal.at, bundle.known_at)
        self.assertIsNone(actual.days[4].shortfall_kg)

    def test_first_signal_can_follow_midday_forecast_input(self):
        bundle = Bundle.model_validate(self.packages[YANA]["bundle"])
        release = datetime(2026, 9, 21, 3, 17, tzinfo=UTC)
        reading = next(item for item in bundle.hydro[0].readings if item.day == date(2026, 9, 20))
        reading.known_at = release
        before = diagnose(bundle, release - timedelta(seconds=1), "ust-kuyga", "food")
        after = diagnose(bundle, release, "ust-kuyga", "food")
        self.assertIsNone(before.first_signal)
        self.assertEqual(after.first_signal.at, release)
        self.assertEqual(after.first_signal.shortfall_kg, 8000)
        self.assertIsNone(after.days[-1].shortfall_kg)

    def test_calendar_changes_only_when_known_and_when_due(self):
        bundle = Bundle.model_validate(self.packages[YANA]["bundle"])
        bundle.plans[0].known_at = datetime(2026, 9, 21, 11, 45, tzinfo=UTC)

        def assess(moment):
            return diagnose(bundle, moment, "ust-kuyga", "food").current

        second = timedelta(seconds=1)
        self.assertIsNone(assess(bundle.plans[0].known_at - second).due_kg)
        self.assertEqual(assess(bundle.plans[0].known_at).due_kg, 0)
        self.assertEqual(assess(bundle.shipment.deadline - second).gap_kg, 0)
        self.assertEqual(assess(bundle.shipment.deadline).gap_kg, 8000)

    def test_calendar_does_not_underflow_on_very_early_cutoff(self):
        report = self.report("0001-01-03T00:00:00Z")
        self.assertEqual(len(report["days"]), 3)
        self.assertIsNone(report["first_signal"])

    def test_basin_numbers_only_after_publication_becomes_available(self):
        self.assertEqual(self.report("2026-10-19T23:59:59Z")["basin_summaries"], [])
        summary, = self.report("2026-10-20T00:00:00Z")["basin_summaries"]
        self.assertEqual((summary["plan_minus_delivered_t"], summary["shipped_minus_delivered_t"]), (59830, 33490))
        self.assertEqual((summary["as_at"], summary["known_at"]), ("2026-09-29T00:00:00Z", "2026-10-20T00:00:00Z"))
        self.assertIn("опубликована 19.10", summary["quality"])

    def test_nonpreset_time(self):
        result = self.report("2026-09-22T15:00:01+09:00")
        current = result["current"]
        self.assertEqual(current["at"], "2026-09-22T06:00:01Z")
        self.assertEqual(current["latest_start"], "2026-09-23T08:00:00Z")
        self.assertEqual(current["mobilization_kg"], 4000)

    def test_indigirka_is_a_modeled_signal_without_yana_publications(self):
        result = self.report("2026-09-22T00:00:00Z", INDIGIRKA)
        self.assertEqual(result["basin_summaries"], [])
        signal = result["first_signal"]
        self.assertEqual((signal["shortfall_kg"], signal["hours_to_deadline"], signal["hours_to_latest_start"]), (40000, 144, 46))
        self.assertIsNone(signal["source_ref"])

import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Bundle
from forecast.stations import station_level_forecast

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"
CUTOFF = datetime(2026, 9, 22, tzinfo=UTC)
REVISION = "0" * 64


class StationForecastTests(unittest.TestCase):
    def setUp(self):
        self.bundle = Bundle.model_validate_json(
            (DATA / "demo-indigirka-coal-v1.json").read_bytes()
        )

    def report(self, point="belaya-gora", as_of=CUTOFF):
        return station_level_forecast(self.bundle, as_of, point, REVISION)

    def test_two_indigirka_gauges_and_seven_horizons(self):
        expected = {
            "belaya-gora": ("Белая Гора", 499, 491.8, -7.2, 17.9, 20.7),
            "chokurdakh": ("Чокурдах", 418, 418, 0, 12, 11.9),
        }
        for point, measures in expected.items():
            with self.subTest(point=point):
                report = self.report(point)
                first = report.forecast.daily[0]
                self.assertEqual(
                    report.forecast.segment, f"Индигирка · гидропост {report.gauge}"
                )
                self.assertEqual(report.revision, REVISION)
                self.assertEqual(report.observation_count, 117)
                self.assertEqual(report.latest.day, date(2026, 9, 21))
                self.assertEqual(report.latest.known_at, CUTOFF)
                self.assertIn("21-09-2026", report.latest.source_ref)
                self.assertEqual(first.day, CUTOFF.date())
                self.assertEqual(first.n, 115)
                self.assertEqual(len(report.forecast.daily), 7)
                self.assertEqual(
                    (
                        report.gauge,
                        report.latest.level_cm,
                        first.estimate_cm,
                        first.change_from_observation_cm,
                        first.historical_mae_cm,
                        first.persistence_mae_cm,
                    ),
                    measures,
                )
                self.assertTrue(
                    all(day.cautious_cm is None for day in report.forecast.daily)
                )

    def test_publication_cutoff_excludes_unknown_values(self):
        just_before = CUTOFF - timedelta(microseconds=1)
        early = self.report(as_of=just_before)
        self.assertEqual(early.latest.day, date(2026, 9, 20))
        self.assertEqual(early.observation_count, 116)
        before = self.report()
        for bulletin in self.bundle.station_levels.bulletins:
            if bulletin.known_at > CUTOFF:
                bulletin.levels_cm["belaya-gora"] = 9999
        self.assertEqual(self.report(), before)

    def test_stale_station_levels_and_shipping_snapshot_remain_separate(self):
        stale = self.report(as_of=datetime(2026, 10, 20, tzinfo=UTC))
        self.assertEqual(stale.observation_count, 137)
        self.assertEqual(stale.latest.day, date(2026, 10, 11))
        self.assertIsNone(stale.forecast)
        self.assertEqual(stale.missing_reason, "stale_observations")
        view = snapshot(self.bundle, CUTOFF, "belaya-gora", "coal")
        self.assertFalse(any("гидропост" in report.segment for report in view.evidence))
        self.assertEqual(view.depth_windows, [])
        self.assertEqual(view.risk.expected_kg, 80000)

    def test_older_revision_and_unknown_point(self):
        older = self.bundle.model_copy(update={"station_levels": None})
        report = station_level_forecast(older, CUTOFF, "belaya-gora", REVISION)
        self.assertIsNone(report.forecast)
        self.assertEqual(report.missing_reason, "no_station_data")
        with self.assertRaises(ValueError):
            self.report("unknown")

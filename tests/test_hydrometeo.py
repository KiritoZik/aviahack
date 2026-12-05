import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from contracts.decision import Bundle
from forecast.hydrometeo import HydroArchive, hydrometeo_view

ROOT = Path(__file__).resolve().parents[1]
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
            (ROOT / "data/processed/hydrometeo-v1.json").read_bytes()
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

    def test_benchmark_uses_approved_discharge_at_held_out_seasons(self):
        for basin in self.archive.basins.values():
            discharge = basin.discharge
            self.assertLess(discharge.train_years[1], discharge.test_years[0])
            self.assertEqual(
                [row.horizon_days for row in discharge.benchmark], [3, 7, 14]
            )
            self.assertLess(discharge.approved_days, discharge.days)
            for row in discharge.benchmark:
                self.assertGreater(row.test_pairs, 0)
                self.assertTrue(
                    all(
                        discharge.test_years[0] <= year <= discharge.test_years[1]
                        for year in row.test_seasons
                    )
                )
        self.assertEqual(self.archive.coverage.labelled_river_ice_seasons, 0)

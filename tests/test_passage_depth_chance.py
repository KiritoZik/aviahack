import json
import unittest
from datetime import UTC, date, datetime, timedelta, timezone
from pathlib import Path

from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Bundle, Evidence, Leg
from contracts.decision import Path as SailingPath
from forecast.river import PassageForecast, Prediction, forecast, passage_depth_windows
from logistics.evaluation.replay import compare

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"
CUTOFF = datetime(2026, 9, 22, tzinfo=UTC)
YANA = "yana-food-v2"


class PassageDepthChanceTests(unittest.TestCase):
    def setUp(self):
        self.bundle = Bundle.model_validate_json((DATA / f"{YANA}.json").read_bytes())
        self.outcomes = [
            Evidence.model_validate(row)
            for row in json.loads((DATA / f"{YANA}.outcomes.json").read_bytes())
        ]

    def windows(self):
        series = self.bundle.hydro[0]
        shipment = self.bundle.shipment
        return passage_depth_windows(
            [shipment.baseline, *shipment.alternatives],
            {series.segment: forecast(series, CUTOFF)},
        )

    def view(self):
        return snapshot(self.bundle, CUTOFF, "ust-kuyga", "food")

    def test_yana_estimates_and_followup_on_all_seven_horizons(self):
        windows = self.windows()
        self.assertEqual(
            [
                (w.required_depth_cm, w.matching_cases, w.calibration_cases)
                for w in windows
            ],
            [(175, 7, 42), (120, 41, 44), (105, 38, 42)],
        )
        self.assertEqual([w.probability for w in windows], [7 / 42, 41 / 44, 38 / 42])
        report = compare(self.view(), self.outcomes, self.bundle)
        self.assertEqual(
            [row.horizon_days for row in report.hydro_validation], list(range(1, 8))
        )
        self.assertEqual(
            [row.actual_depth_cm for row in report.hydro_validation],
            [160, 155, 135, 105, 105, 105, 100],
        )
        sept_25 = report.hydro_validation[3]
        self.assertEqual(sept_25.target_date, date(2026, 9, 25))
        self.assertEqual(sept_25.actual_available_at, datetime(2026, 9, 26, tzinfo=UTC))
        self.assertEqual(
            (
                sept_25.forecast_depth_cm,
                sept_25.cautious_depth_cm,
                sept_25.absolute_error_cm,
            ),
            (160, 110, 55),
        )
        self.assertEqual(
            (sept_25.historical_mae_cm, sept_25.persistence_mae_cm, sept_25.n),
            (33.6, 33.6, 39),
        )

    def test_future_observations_cannot_change_release_or_depth_chance(self):
        previous_windows = self.windows()
        previous_view = self.view()
        for reading in self.bundle.hydro[0].readings:
            if reading.known_at > CUTOFF:
                reading.level_cm = 900
                reading.depth_cm = 900
        outcome = next(
            row
            for row in self.outcomes
            if row.period.start == datetime(2026, 9, 24, 14, tzinfo=UTC)
            and row.unit == "см"
        )
        outcome.value = "145"
        self.assertEqual(self.windows(), previous_windows)
        self.assertEqual(self.view(), previous_view)
        verification = compare(
            self.view(), self.outcomes, self.bundle
        ).hydro_validation[3]
        self.assertEqual(
            (verification.actual_depth_cm, verification.absolute_error_cm), (145, 15)
        )

    def test_two_days_are_compared_at_joint_historical_origins(self):
        first = date(2026, 9, 25)
        second = first + timedelta(days=1)
        origins = [date(2026, 8, day) for day in range(1, 10)]

        def prediction(errors):
            return Prediction(100, 80, 0, len(errors), 10, 10, errors)

        first_errors = {
            origin: (-10 if idx % 2 else 10) for idx, origin in enumerate(origins[:8])
        }
        second_errors = {origin: -error for origin, error in first_errors.items()}
        water = PassageForecast(
            "training",
            timezone(timedelta(hours=10)),
            {
                first: prediction(first_errors),
                second: prediction(second_errors),
            },
            [],
        )
        leg = Leg(
            segment="training",
            origin="a",
            destination="b",
            mode="river",
            operation="sail",
            start=datetime(2026, 9, 25, 13, tzinfo=UTC),
            end=datetime(2026, 9, 25, 15, tzinfo=UTC),
            resources=["training-vessel"],
            window=None,
            depth_m=None,
            draft_m=0.9,
            margin_m=0.1,
            bans=[],
            transfer_kg_h=None,
        )
        path = SailingPath(
            id="training-path",
            label="Учебный рейс",
            legs=[leg],
            mobilize_h=0,
            rate_rub_kg=1,
            exposure=0,
        )
        windows = passage_depth_windows([path], {water.segment: water})
        self.assertEqual((windows[0].first_date, windows[0].last_date), (first, second))
        self.assertEqual(
            (
                windows[0].matching_cases,
                windows[0].calibration_cases,
                windows[0].probability,
            ),
            (0, 8, 0),
        )

        del second_errors[origins[0]]
        second_errors[origins[8]] = -10
        sparse = passage_depth_windows([path], {water.segment: water})[0]
        self.assertEqual(
            (sparse.matching_cases, sparse.calibration_cases, sparse.probability),
            (0, 7, None),
        )

        water.depths.pop(second)
        missing = passage_depth_windows([path], {water.segment: water})[0]
        self.assertEqual(
            (missing.matching_cases, missing.calibration_cases, missing.probability),
            (None, 0, None),
        )

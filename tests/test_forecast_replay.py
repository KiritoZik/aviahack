import json
import unittest
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Bundle, Evidence, HydroReading, ReachSeries
from forecast.river import forecast
from logistics.evaluation.replay import compare

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"
SCENARIO = "yana-food-v2"
EARLY = datetime(2026, 9, 22, tzinfo=UTC)
LATE = EARLY + timedelta(days=2)


class ForecastReplayTests(unittest.TestCase):
    def setUp(self):
        self.bundle = Bundle.model_validate_json(
            (DATA / f"{SCENARIO}.json").read_bytes()
        )
        self.outcomes = [
            Evidence.model_validate(row)
            for row in json.loads((DATA / f"{SCENARIO}.outcomes.json").read_bytes())
        ]

    def view(self, as_of=EARLY):
        return snapshot(
            self.bundle, as_of, self.bundle.shipment.point, self.bundle.shipment.cargo
        )

    def test_exact_local_date_passage_and_thresholds(self):
        view = self.view()
        result = compare(view, self.outcomes, self.bundle)
        main, accelerated, reserve = result.hydro_checks
        self.assertEqual(main.target_date, date(2026, 9, 24))
        self.assertEqual(main.actual_available_at, datetime(2026, 9, 25, tzinfo=UTC))
        self.assertIn("24-09-2026", main.actual_source_ref)
        self.assertEqual(
            (main.forecast_depth_cm, main.cautious_depth_cm, main.actual_depth_cm),
            (152.8, 112.8, 135),
        )
        self.assertEqual(main.required_depth_cm, 175)
        self.assertEqual(
            (main.forecast_passable, main.actual_passable, main.same_condition),
            (False, False, True),
        )
        self.assertEqual(
            (main.historical_mae_cm, main.persistence_mae_cm, main.n), (27.8, 28.2, 42)
        )

        self.assertEqual(
            (accelerated.target_date, accelerated.actual_depth_cm),
            (date(2026, 9, 23), 155),
        )
        self.assertEqual(
            (accelerated.required_depth_cm, reserve.required_depth_cm), (120, 105)
        )
        for check in (accelerated, reserve):
            self.assertEqual(
                (check.forecast_passable, check.actual_passable, check.same_condition),
                (True, True, True),
            )
        self.assertEqual(view.risk.expected_kg, 0)
        self.assertEqual(
            [x.deadline_kg for x in result.alternatives], [8000, 8000, 8000]
        )

    def test_later_measurements_are_isolated_from_decision(self):
        before = self.view()
        main = compare(before, self.outcomes, self.bundle).hydro_checks[0]
        actual = next(
            x for x in self.outcomes if x.source_ref == main.actual_source_ref
        )
        actual.value = "200"
        for reading in self.bundle.hydro[0].readings:
            if reading.known_at > EARLY:
                reading.level_cm = 9999
                reading.depth_cm = 9999
        after = self.view()
        revised = compare(after, self.outcomes, self.bundle).hydro_checks[0]
        self.assertEqual(before, after)
        self.assertEqual(main.forecast_depth_cm, revised.forecast_depth_cm)
        self.assertTrue(revised.actual_passable)
        self.assertFalse(revised.same_condition)

    def test_does_not_substitute_other_days_reaches_or_non_exact_values(self):
        view = self.view()
        main = compare(view, self.outcomes, self.bundle).hydro_checks[0]
        actual = next(
            x for x in self.outcomes if x.source_ref == main.actual_source_ref
        )
        other_outcomes = [x for x in self.outcomes if x is not actual]
        other_outcomes.extend(
            [
                actual.model_copy(update={"segment": "Янский бар"}),
                actual.model_copy(update={"value": ">140"}),
                actual.model_copy(update={"measure": "Уровень воды"}),
                actual.model_copy(update={"known_at": EARLY, "issued_at": EARLY}),
            ]
        )
        unmatched = compare(view, other_outcomes, self.bundle).hydro_checks[0]
        self.assertEqual(unmatched.forecast_depth_cm, main.forecast_depth_cm)
        self.assertIsNone(unmatched.actual_depth_cm)
        self.assertIsNone(unmatched.actual_available_at)
        self.assertIsNone(unmatched.same_condition)

    def test_no_remaining_forecast_is_not_recreated_after_the_fact(self):
        late = compare(self.view(LATE), self.outcomes, self.bundle)
        self.assertEqual([row.value for row in late.observed], ["160", "155"])
        self.assertFalse(
            any(row.target_date == date(2026, 9, 23) for row in late.hydro_checks)
        )
        october = compare(
            self.view(datetime(2026, 10, 20, tzinfo=UTC)), self.outcomes, self.bundle
        )
        self.assertEqual(october.hydro_checks, [])
        self.assertEqual(october.later, [])

    def test_persistence_fallback_does_not_replace_past_errors(self):
        series = self.bundle.hydro[0]
        cutoff = datetime(2026, 9, 6, tzinfo=UTC)
        prediction = forecast(series, cutoff).depths[date(2026, 9, 6)]
        self.assertEqual(
            (prediction.value, prediction.weight, prediction.n), (190, 0, 31)
        )
        self.assertGreater(prediction.mae, prediction.persistence_mae)
        recovered = forecast(series, EARLY).depths[date(2026, 9, 22)]
        self.assertGreater(recovered.weight, 0)

    def test_calibration_only_scores_known_exact_labels_on_equal_dates(self):
        def reading(day, depth, available_day):
            return HydroReading(
                day=date(2026, 9, day),
                known_at=datetime.combine(date(2026, 9, available_day), time.min, UTC),
                depth_cm=depth,
                level_cm=None,
                source_ref=f"source-{day}",
            )

        series = ReachSeries(
            segment="Учебный участок",
            gauge="Учебный пост",
            local_offset_h=10,
            readings=[
                reading(1, 180, 2),
                reading(2, 160, 3),
                reading(3, 105, 7),
                reading(4, None, 5),
                reading(5, 130, 6),
                reading(6, 99, 7),
            ],
        )
        early = forecast(series, datetime(2026, 9, 6, tzinfo=UTC)).depths[
            date(2026, 9, 6)
        ]
        self.assertEqual(
            (early.value, early.n, early.mae, early.persistence_mae), (130, 1, 20, 20)
        )
        self.assertIsNone(early.lower)
        late = forecast(series, datetime(2026, 9, 7, tzinfo=UTC)).depths[
            date(2026, 9, 7)
        ]
        self.assertEqual(
            (late.value, late.n, late.mae, late.persistence_mae),
            (99, 3, 106 / 3, 106 / 3),
        )

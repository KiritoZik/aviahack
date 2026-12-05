import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from contracts.decision import Bundle
from forecast.river import forecast
from logistics.risks.contingency import plan_contingency

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic" / "yana-food-v2.json"
EARLY = datetime(2026, 9, 22, tzinfo=UTC)
LATE = EARLY + timedelta(days=2)


class ContingencyTests(unittest.TestCase):
    def setUp(self):
        self.bundle = Bundle.model_validate_json(DATA.read_bytes())

    def analyze(self, as_of=LATE, **kwargs):
        bundle = self.bundle
        return plan_contingency(
            bundle.shipment, bundle.contingency, bundle.resources, bundle.evidence,
            as_of, accepted=kwargs.pop("accepted", 0),
            forecasts={series.segment: forecast(series, as_of) for series in bundle.hydro}, **kwargs,
        )

    def test_water_sailing_combinations_before_emergency_release(self):
        self.assertIsNone(self.analyze(EARLY - timedelta(seconds=1)))
        view = self.analyze(EARLY)
        self.assertEqual([c.path_id for c in view.candidates], ["yana-shallow", "yana-reserve"])
        low_exposure, cheap, fast = view.plans
        self.assertEqual([p.deadline_kg for p in view.plans], [8000, 8000, 8000])
        self.assertEqual([(m.path_id, m.kg) for m in cheap.moves], [("yana-reserve", 4000), ("yana-shallow", 4000)])
        self.assertEqual([p.transport_cost_rub for p in view.plans], [112_000, 100_000, 112_000])
        self.assertLess(fast.acceptance_at, cheap.acceptance_at)
        self.assertLess(low_exposure.exposure_kg_points, cheap.exposure_kg_points)

    def test_two_independent_aircraft_partial_load_when_water_and_road_are_closed(self):
        view = self.analyze()
        candidates = {c.path_id: c for c in view.candidates}
        for path_id in ("yana-shallow", "yana-reserve", "yana-winter-road"):
            self.assertEqual(candidates[path_id].status, "excluded")
        self.assertGreater(candidates["yana-winter-road"].acceptance_at, self.bundle.shipment.deadline)
        self.assertIn("окно", candidates["yana-air-a-fast"].assumptions)
        self.assertEqual(view.origin_class, "synthetic")
        self.assertEqual(view.shortfall_without_reserve_rub, 2_400_000)
        for plan in view.plans:
            self.assertEqual((plan.deadline_kg, plan.shortfall_kg, plan.remaining_kg), (5500, 2500, 2500))
            self.assertEqual(sum(m.volume_m3 for m in plan.moves), 11)
            self.assertEqual(plan.shortfall_cost_rub, 750_000)
            self.assertEqual(plan.total_cost_rub, plan.transport_cost_rub + plan.shortfall_cost_rub)
        low_exposure, cheap, fast = view.plans
        self.assertEqual([p.total_cost_rub for p in view.plans], [1_385_000, 1_330_000, 1_385_000])
        self.assertEqual([p.exposure_kg_points for p in view.plans], [8500, 13_500, 8500])
        self.assertEqual(low_exposure.moves[0].path_id, "yana-air-a-fast")
        self.assertEqual(cheap.moves[0].path_id, "yana-air-a-late")
        self.assertEqual(fast.latest_start, LATE + timedelta(hours=2))
        self.assertEqual(cheap.latest_start, LATE + timedelta(hours=3))
        self.assertEqual(fast.acceptance_at, LATE + timedelta(hours=11))
        self.assertEqual(
            [(s.shortfall_rub_kg, s.load.deadline_kg, s.load.total_cost_rub) for s in view.economic_scenarios],
            [(75, 0, 600_000), (100, 2500, 750_000), (300, 5500, 1_330_000)],
        )

    def test_booking_blocks_aircraft_during_approach(self):
        aircraft = next(r for r in self.bundle.resources if r.id == "yana-training-air-b")
        aircraft.bookings[0].start = LATE + timedelta(hours=6, minutes=30)
        view = self.analyze()
        blocked = next(c for c in view.candidates if c.path_id == "yana-air-b")
        self.assertEqual(blocked.status, "excluded")
        self.assertTrue(any("занят" in reason for reason in blocked.reasons))
        self.assertTrue(all(plan.deadline_kg == 2500 for plan in view.plans))
        self.assertEqual(aircraft.bookings[0].shipment_id, "yana-training-air-booked")

    def test_one_aircraft_cannot_start_a_second_trip_without_positioning(self):
        second = next(p for p in self.bundle.shipment.contingency_paths if p.id == "yana-air-a-late")
        second.legs[0].start = LATE + timedelta(hours=9)
        view = self.analyze()
        self.assertTrue(all(plan.deadline_kg == 5500 for plan in view.plans))
        self.assertTrue(all(len(plan.moves) == 2 for plan in view.plans))

    def test_fixed_cost_and_penalty_can_favor_less_than_the_maximum_volume(self):
        self.bundle.contingency.shortfall_rub_kg = 100
        partial = self.analyze()
        self.assertEqual([plan.deadline_kg for plan in partial.plans], [5500, 5500, 5500])
        self.assertEqual([(m.path_id, m.kg) for m in partial.economic.moves], [("yana-air-a-late", 2500)])
        self.assertEqual(partial.economic.total_cost_rub, 750_000)
        self.assertLess(partial.economic.total_cost_rub, partial.shortfall_without_reserve_rub)
        self.assertEqual(partial.economic.shortfall_kg, 5500)

        self.bundle.contingency.shortfall_rub_kg = 75
        no_reserve = self.analyze().economic
        self.assertEqual(no_reserve.moves, [])
        self.assertEqual(no_reserve.total_cost_rub, 600_000)

    def test_late_acceptance_changes_available_stock_but_not_timely_execution(self):
        view = self.analyze(accepted=4000, timely_accepted=2000)
        for plan in view.plans:
            self.assertEqual((plan.deadline_kg, plan.remaining_kg, plan.shortfall_kg), (6000, 0, 2000))
            self.assertEqual(sum(move.kg for move in plan.moves), 4000)

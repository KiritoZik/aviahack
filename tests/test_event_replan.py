import json
import unittest
from datetime import datetime
from pathlib import Path

from contracts.decision import Booking, Bundle, Period
from contracts.event_replan import EventReplanInput, ReachDepthEvent
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import (
    YANA_SHORTFALL_RATES,
    YANA_UNIT_KG,
    prepare_yana_case,
)

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"


def utc(day, time="00:00:00"):
    return datetime.fromisoformat(f"2026-09-{day:02d}T{time}Z")


class EventReplanTests(unittest.TestCase):
    def setUp(self):
        raw = json.loads((DATA / "yana-food-v2.json").read_text())
        raw["allocation"] = json.loads((DATA / "yana-food-v2.allocation.json").read_text())
        bundle = Bundle.model_validate(raw)
        manifest, fleet, trips = prepare_yana_case(bundle)
        shared = trips[0].path
        before = ReachDepthEvent(
            event_id="early-depth", segment=shared.legs[0].segment, depth_cm=135,
            measured_at=utc(21, "23:45:00"), known_at=utc(22),
            validity=shared.legs[0].window, source_ref="tests/test_event_replan.py",
        )
        update = before.model_copy(update={
            "event_id": "new-depth", "depth_cm": 104, "measured_at": utc(22, "01:45:00"),
            "known_at": utc(22, "02:00:00"),
        })
        self.data = EventReplanInput(
            as_of=utc(22), revision="training", manifest=manifest, fleet=fleet,
            trips=trips, events=[before, update], unit_kg=YANA_UNIT_KG, shortfall_rates=YANA_SHORTFALL_RATES,
            receipts=bundle.receipts,
        )

    def solve(self, as_of):
        return solve_event_replan(self.data.model_copy(update={"as_of": as_of}))

    def test_exact_common_load_and_economics_before_new_event(self):
        before = self.solve(utc(22, "01:59:59"))
        self.assertEqual([row.delivered_kg for row in before.baseline.rows], [4000, 3000, 2000])
        self.assertEqual(before.trips[0].event_id, "early-depth")
        self.assertEqual(before.trips[1].status, "standby")
        for plan in before.plans:
            self.assertEqual([row.delivered_kg for row in plan.rows], [8000, 1000, 0])
            self.assertEqual((plan.delivered_kg, plan.critical_shortfall_kg, plan.remaining_kg), (9000, 0, 6000))
            self.assertEqual((plan.direct_cost_rub, plan.shortfall_cost_rub, plan.total_cost_rub), (171_000, 330_000, 501_000))
            self.assertEqual((plan.moves[0].volume_m3, plan.moves[0].draft_cm), (18, 107.2))

    def test_observation_reduces_shared_capacity_and_enables_independent_reserve(self):
        after = self.solve(utc(22, "02:00:00"))
        self.assertEqual(after.status, "partial")
        self.assertEqual(after.trips[0].event_id, "new-depth")
        self.assertEqual(after.trips[0].max_kg, 4000)
        self.assertEqual(after.trips[1].max_kg, 4500)
        self.assertEqual([row.delivered_kg for row in after.baseline.rows], [4000, 0, 0])
        self.assertEqual(after.baseline.total_cost_rub, 1_721_000)
        self.assertEqual({plan.strategy for plan in after.plans}, {"critical", "direct_cost", "total_cost"})
        self.assertEqual(after.hard_floor_kg, {1: 8000, 2: 0})
        for plan in after.plans:
            self.assertEqual([row.delivered_kg for row in plan.rows], [8000, 0, 0])
            self.assertEqual([move.kg for move in plan.moves], [4000, 4000])
            self.assertEqual([move.draft_cm for move in plan.moves], [93.2, 92])
            self.assertEqual((plan.direct_cost_rub, plan.shortfall_cost_rub, plan.total_cost_rub), (169_000, 420_000, 589_000))
            self.assertEqual(plan.latest_start, utc(22, "04:00:00"))
            self.assertEqual(plan.acceptance_at, utc(24, "06:00:00"))

    def test_adjacent_booking_stays_valid_and_overlap_excludes_the_reserve(self):
        reserve = next(r for r in self.data.fleet if r.id == "yana-training-reserve")
        reserve.bookings.append(Booking(shipment_id="another-lot", start=utc(24, "06:00:00"), end=utc(24, "14:00:00")))
        self.assertEqual(self.solve(utc(22, "02:00:00")).plans[0].delivered_kg, 8000)
        reserve.bookings[-1].start = utc(24, "05:59:59")
        after = self.solve(utc(22, "02:00:00"))
        self.assertEqual(after.plans[0].delivered_kg, 4000)
        self.assertEqual(after.plans[0].critical_shortfall_kg, 4000)
        self.assertTrue(any("занят" in reason for reason in after.trips[1].reasons))
        self.assertEqual(reserve.bookings[-1].shipment_id, "another-lot")

    def test_missing_partial_and_closed_observation_are_reported(self):
        newest = self.data.events[-1]
        newest.validity = Period(start=utc(23, "01:00:00"), end=utc(24, "01:00:00"))
        original_period = self.data.events[0].validity
        self.data.events = [newest]
        lacking = self.solve(utc(22, "02:00:00"))
        self.assertEqual(lacking.status, "conditional")
        self.assertEqual(lacking.plans, [])
        self.assertEqual([trip.max_kg for trip in lacking.trips], [None, None])
        self.assertIsNone(lacking.hard_floor_kg)
        newest.validity = original_period
        newest.depth_cm = 80
        closed = self.solve(utc(22, "02:00:00"))
        self.assertEqual(closed.status, "closed")
        self.assertEqual(closed.plans, [])
        self.assertEqual([trip.max_kg for trip in closed.trips], [0, 0])

    def test_mobilization_uses_occupied_window_including_approach(self):
        self.assertEqual(self.solve(utc(22, "04:00:00")).plans[0].delivered_kg, 8000)
        after = self.solve(utc(22, "04:00:01"))
        self.assertEqual(after.plans[0].delivered_kg, 4000)
        self.assertEqual(after.plans[0].latest_start, utc(23, "08:00:00"))

    def test_stricter_sounding_changes_latest_start_at_the_same_cutoff(self):
        self.data.events[-1].depth_cm = 93
        stress = self.solve(utc(22, "02:00:00"))
        self.assertEqual([trip.max_kg for trip in stress.trips], [0, 1000])
        self.assertEqual(stress.hard_floor_kg, {1: 1000, 2: 0})
        self.assertEqual(stress.status, "partial")
        for plan in stress.plans:
            self.assertEqual((plan.delivered_kg, plan.critical_shortfall_kg, plan.remaining_kg), (1000, 7000, 14_000))
            self.assertEqual((plan.direct_cost_rub, plan.shortfall_cost_rub, plan.total_cost_rub), (35_000, 2_520_000, 2_555_000))
            self.assertEqual(plan.latest_start, utc(23, "08:00:00"))

    def test_direct_and_total_cost_policies_keep_the_same_priority_floor(self):
        for demand in self.data.manifest.demands[:2]:
            demand.shipment.mass_kg = 1000
            demand.shipment.volume_m3 = 2
            demand.planned_kg = 1000
        result = self.solve(utc(22))
        critical, direct, total = result.plans
        self.assertEqual(result.hard_floor_kg, {1: 1000, 2: 1000})
        self.assertEqual([row.delivered_kg for row in critical.rows], [1000, 1000, 3000])
        self.assertEqual([row.delivered_kg for row in direct.rows], [1000, 1000, 0])
        self.assertEqual([row.delivered_kg for row in total.rows], [1000, 1000, 3000])
        self.assertLess(direct.direct_cost_rub, total.direct_cost_rub)
        self.assertGreater(direct.total_cost_rub, total.total_cost_rub)

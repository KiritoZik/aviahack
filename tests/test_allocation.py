import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from arcticflow.monitoring.snapshot import snapshot
from contracts.decision import Booking, Bundle, Receipt
from forecast.river import forecast
from logistics.routing.allocation import allocate

DATA = Path(__file__).resolve().parents[1] / "data" / "synthetic"
EARLY = datetime(2026, 9, 22, tzinfo=UTC)


class AllocationTests(unittest.TestCase):
    def setUp(self):
        data = json.loads((DATA / "yana-food-v2.json").read_text())
        data["allocation"] = json.loads((DATA / "yana-food-v2.allocation.json").read_text())
        self.bundle = Bundle.model_validate(data)
        self.case = self.bundle.allocation
        self.resource = next(r for r in self.bundle.resources if r.id == self.case.resource_id)
        self.forecasts = {s.segment: forecast(s, EARLY) for s in self.bundle.hydro}

    def allocation(self, as_of=EARLY, forecasts=None):
        return allocate(
            self.case, self.bundle.resources, as_of,
            self.forecasts if forecasts is None else forecasts,
            self.bundle.evidence, self.bundle.receipts,
        )

    def test_snapshot_matches_the_hand_calculation(self):
        view = snapshot(self.bundle, EARLY, "ust-kuyga", "food")
        allocation = view.allocation
        self.assertEqual(view.totals.accepted_kg, 0)
        self.assertEqual((allocation.capacity_kg, allocation.capacity_m3), (10_000, 18))
        self.assertEqual(
            (allocation.baseline.loaded_kg, allocation.baseline.loaded_m3,
             allocation.baseline.remaining_kg),
            (9000, 16, 6000),
        )
        self.assertEqual(
            (allocation.adjusted.loaded_kg, allocation.adjusted.loaded_m3,
             allocation.adjusted.remaining_kg),
            (9000, 18, 6000),
        )
        self.assertEqual(
            [(r.priority, r.requested_kg, r.baseline_kg, r.adjusted_kg, r.remaining_kg)
             for r in allocation.rows],
            [(1, 8000, 4000, 8000, 0), (2, 4000, 3000, 1000, 3000), (3, 3000, 2000, 0, 3000)],
        )
        self.assertEqual(allocation.rows[0].lot, self.bundle.shipment.lot)
        self.assertEqual(allocation.period.start, EARLY + timedelta(hours=22))
        self.assertEqual(allocation.period.end, allocation.protected_bookings[0].start)
        self.assertEqual(allocation.protected_bookings, self.resource.bookings)
        for row in allocation.rows[1:]:
            self.assertTrue(any("объёмом трюма" in reason for reason in row.reasons))

    def test_protected_approach_interval(self):
        approach = EARLY + timedelta(hours=22)
        existing = Booking(
            shipment_id="different-shipment",
            start=approach + timedelta(hours=1),
            end=approach + timedelta(minutes=90),
        )
        self.resource.bookings.append(existing)
        allocation = self.allocation()
        self.assertEqual(allocation.baseline.loaded_kg, 0)
        self.assertEqual(allocation.adjusted.loaded_kg, 0)
        self.assertIn(existing, allocation.protected_bookings)
        self.assertIn(existing, self.resource.bookings)
        for row in allocation.rows:
            self.assertTrue(any("занят" in reason for reason in row.reasons))

    def test_information_cutoff_and_mobilization(self):
        self.assertIsNone(self.allocation(as_of=EARLY - timedelta(seconds=1)))
        blocked = self.allocation(as_of=EARLY + timedelta(hours=4, seconds=1))
        self.assertEqual(blocked.adjusted.loaded_kg, 0)
        self.assertIn("Прошёл срок мобилизации", blocked.rows[0].reasons)

        unknown = self.allocation(forecasts={})
        self.assertEqual(unknown.adjusted.remaining_kg, 15_000)
        self.assertTrue(any("нет глубины" in reason for reason in unknown.rows[0].reasons))

    def test_incompatible_cargo_is_not_loaded(self):
        self.resource.cargoes.remove("food")
        allocation = self.allocation()
        self.assertEqual([r.adjusted_kg for r in allocation.rows], [0, 4000, 3000])
        self.assertTrue(any("груз несовместим" in reason for reason in allocation.rows[0].reasons))

    def test_priority_does_not_depend_on_manifest_order_and_mass_is_limited(self):
        self.case.demands.reverse()
        self.resource.capacity_kg = 7_500
        self.resource.capacity_m3 = 30
        allocation = self.allocation()
        self.assertEqual([r.baseline_kg for r in allocation.rows], [2500, 3000, 2000])
        self.assertEqual([r.adjusted_kg for r in allocation.rows], [7500, 0, 0])
        self.assertEqual(allocation.adjusted.loaded_kg, self.resource.capacity_kg)
        self.assertEqual(allocation.adjusted.loaded_m3, 15)

    def test_only_the_latest_known_final_act_changes_the_stock(self):
        s = self.bundle.shipment
        original = Receipt(
            node=s.point, act_id="final", lot=s.lot, point=s.point, cargo=s.cargo,
            kind="final", kg=1000, occurred_at=EARLY - timedelta(days=1),
            known_at=EARLY - timedelta(hours=2),
        )
        revised = original.model_copy(update={"kg": 1500, "known_at": EARLY - timedelta(hours=1)})
        future = original.model_copy(update={"kg": 2000, "known_at": EARLY + timedelta(hours=1)})
        self.bundle.receipts.extend([revised, original, future])

        self.assertEqual(self.allocation().rows[0].requested_kg, 6500)

        wrong_node = original.model_copy(update={"node": s.origin, "known_at": EARLY})
        self.bundle.receipts.append(wrong_node)
        self.assertEqual(self.allocation().rows[0].requested_kg, 8000)

import unittest
from datetime import datetime, timedelta
from pathlib import Path

from arcticflow.monitoring.carrier_replay import input_pair
from arcticflow.monitoring.seasonal import evidence_at
from contracts.decision import Booking, Bundle
from contracts.event_replan import SeasonalNotice
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.seasonal_limits import road_limits

DATA = Path(__file__).resolve().parents[1] / "data/synthetic"


def puzzle(scenario, cutoff):
    bundle = Bundle.model_validate_json((DATA / f"{scenario}.json").read_bytes())
    return input_pair(bundle, datetime.fromisoformat(cutoff), None, [])[1]


class SeasonalDispatchTests(unittest.TestCase):
    def test_only_the_available_road_order_changes_shared_load(self):
        for cutoff, expected in [("2026-11-30T23:59:59Z", 0), ("2026-12-02T00:00:00Z", 4000),
                                 ("2026-12-04T23:59:59Z", 4000), ("2026-12-05T00:00:00Z", 8000)]:
            data = puzzle("winter-yana-v1", cutoff)
            result = solve_event_replan(data)
            if expected == 0:
                self.assertEqual(result.status, "conditional")
                self.assertEqual(result.baseline.delivered_kg, 0)
                self.assertIsNone(result.trips[0].max_kg)
                self.assertFalse(result.plans)
                continue
            self.assertEqual(len(result.plans), 3)
            for plan in result.plans:
                self.assertEqual((plan.delivered_kg, plan.remaining_kg), (expected, 8000 - expected))
                if expected:
                    self.assertEqual((len(plan.moves), plan.direct_cost_rub), (1, 32000))
                    move, = plan.moves
                    self.assertEqual(len(move.reservations), 1)
                    self.assertEqual(move.reservations[0].start, move.latest_start)
                    self.assertIsNone(move.draft_cm)
                    self.assertEqual(move.actions[0].operation, "transport")
                    self.assertEqual(sum(r.kg for r in move.assignments), expected)
                else:
                    self.assertEqual(result.trips[0].status, "conditional")

    def test_axle_space_approach_and_other_carrier_hold(self):
        base = puzzle("winter-yana-v1", "2026-12-05T00:00:00Z")
        for mutation, expected, status in [
            (lambda d: d.fleet[0].bookings.append(Booking(shipment_id="another-carrier",
                start="2026-12-05T02:11:00Z", end="2026-12-05T02:12:00Z")), 0, "excluded"),
            (lambda d: setattr(d.trips[0].road_vehicle.axles[0], "limit_kg", None), 0, "conditional"),
            (lambda d: setattr(d.trips[0].road_vehicle.axles[0], "limit_kg", 5000), 4000, "feasible"),
            (lambda d: setattr(d.trips[0].road_vehicle, "convoy_spacing_m", 69), 0, "excluded"),
            (lambda d: setattr(d.fleet[0], "capacity_m3", 12), 4000, "feasible"),
            (lambda d: setattr(d.fleet[0], "node", "other"), 0, "excluded"),
            (lambda d: d.fleet[0].bookings.append(Booking(shipment_id="another-carrier",
                start="2026-12-05T08:59:59Z", end="2026-12-05T10:00:00Z")), 0, "excluded"),
        ]:
            case = base.model_copy(deep=True)
            mutation(case)
            result = solve_event_replan(case)
            plan = result.plans[0] if result.plans else result.baseline
            self.assertEqual((plan.delivered_kg, result.trips[0].status), (expected, status))

    def test_each_road_section_requires_its_own_opening(self):
        data = puzzle("winter-yana-v1", "2026-12-05T00:00:00Z")
        fleet = {r.id:r for r in data.fleet}
        trip = data.trips[0]
        leg = trip.path.legs[0]
        rows = evidence_at(data.as_of)["records"]
        for section, state, capacity in [("kazachye-kresty", "scenario", 8000),
                                        ("kresty-ust-yansk", "scenario", 4000),
                                        ("deputatsky-uyandi", "observed", 0),
                                        ("yana-ust-kuiga-kazachye", "unknown", None),
                                        ("olenegorsk-chokurdakh", "unknown", None)]:
            selected = [r for r in rows if r["section_id"] == section]
            notices = [SeasonalNotice(release_id=r["record_id"], source_sha256=r["sha256"],
                       availability_basis=r["availability_basis"],publication_as_listed=r["publication_as_listed"],
                       section_id=section, measure=r["measure"],authority=r["authority"],state=r["state"],
                       known_at=r["known_at"],start=r["validity"]["start"],end=r["validity"]["end"],
                       gross_limit_kg=r["value"] if r["measure"]=="road_gross_mass_limit_kg" else None,
                       source_ref=r["source_url"],restriction=r["restriction"]) for r in selected]
            limit, = road_limits(leg.model_copy(update={"section_id":section}),trip,
                                 data.model_copy(update={"seasonal_notices":notices}),fleet)
            self.assertEqual((limit.status,limit.max_kg),(state,capacity))
        # A time-limited superseding order cannot revive an earlier open-ended permit.
        latest = next(row for row in data.seasonal_notices if row.release_id == "WR20")
        expired = latest.model_copy(update={"end":leg.start})
        incomplete = data.model_copy(update={"seasonal_notices":[expired if row == latest else row for row in data.seasonal_notices]})
        self.assertEqual(solve_event_replan(incomplete).status, "conditional")
        # Change known before departure but effective for the last second of travel.
        lower = data.seasonal_notices[-1].model_copy(update={"start":leg.end-timedelta(seconds=1),
                                                           "gross_limit_kg":10000})
        data.seasonal_notices.append(lower)
        self.assertEqual(solve_event_replan(data).plans[0].delivered_kg, 4000)

    def test_autumn_window_changes_assignment_and_spring_station_cannot_clear_a_route(self):
        current = puzzle("october-indigirka-v1", "2026-10-03T00:00:00Z")
        shifted = puzzle("october-indigirka-shift-v1", "2026-10-03T00:00:00Z")
        self.assertEqual(current.fleet,shifted.fleet)
        self.assertEqual(current.trips,shifted.trips)
        self.assertEqual(current.scenarios,shifted.scenarios)
        self.assertEqual(current.manifest.demands,shifted.manifest.demands)
        for data, chosen, cost in [(current,"october-early",60000),(shifted,"october-regular",48000)]:
            plan = next(p for p in solve_event_replan(data).plans if p.strategy=="direct_cost")
            self.assertEqual((plan.moves[0].path_id, plan.delivered_kg, plan.direct_cost_rub), (chosen,8000,cost))
            self.assertEqual({row.weather_lead_hours for row in data.scenarios[0].conditions}, {24,48,72})
        row = current.seasonal_notices[0]
        current.seasonal_notices = [row.model_copy(update={"section_id":"yana-yubileynoye","measure":"spring_breakup"})]
        self.assertTrue(all(c.status=="conditional" for c in solve_event_replan(current).trips))
        for cut,count in [("2026-05-29T23:59:59Z",1),("2026-05-30T00:00:00Z",2)]:
            records=evidence_at(datetime.fromisoformat(cut))["records"]
            self.assertEqual(len([r for r in records if r["section_id"]=="yana-yubileynoye"]),count)

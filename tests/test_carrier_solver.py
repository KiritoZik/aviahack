import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.decision import Bundle, Evidence, Period, Receipt
from contracts.event_replan import DepthCondition, OperatingScenario
from logistics.evaluation.economics import project
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import prepare_carrier_case
import test_event_replan as replay_tests

DATA = replay_tests.DATA
utc = replay_tests.utc


class CarrierSolverTests(unittest.TestCase):
    def yana_input(self):
        existing = replay_tests.EventReplanTests()
        existing.setUp()
        return existing.data.model_copy(update={"as_of": utc(22, "02:00:00")})

    def test_foreign_booking_must_leave_the_vessel_at_the_next_port(self):
        from datetime import timedelta
        from contracts.decision import Booking
        from logistics.routing.paths import ResourceUse, booked_position_conflict
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        vessel = next(r for r in data.fleet if r.id == leg.resources[0])
        use = ResourceUse(leg.start, leg.end, leg.origin, leg.destination)
        earlier = Booking(start=leg.start - timedelta(days=1), end=leg.start,
                          shipment_id="other", origin=vessel.node, destination="другой порт")
        self.assertTrue(booked_position_conflict(vessel, use, [earlier]))
        earlier.destination = leg.origin
        self.assertFalse(booked_position_conflict(vessel, use, [earlier]))
        following = Booking(start=leg.end, end=leg.end + timedelta(hours=2),
                            shipment_id="next", origin="удалённый порт", destination="третий порт")
        self.assertTrue(booked_position_conflict(vessel, use, [earlier, following]))

    def test_indivisible_lot_does_not_fit_on_either_vessel(self):
        original = self.yana_input()
        lot = original.manifest.demands[0].shipment.lot
        result = solve_event_replan(original.model_copy(update={"indivisible_lots": {lot}}))
        self.assertEqual(result.plans[0].critical_shortfall_kg, 8000)
        self.assertIn("деление", result.plans[0].rows[0].reasons[0].lower())

    def test_shared_trip_and_transshipment_have_all_reservations(self):
        bundle = Bundle.model_validate_json((DATA / "demo-indigirka-coal-v1.json").read_text())
        case = prepare_carrier_case(bundle, DATA)
        data = case.make_input(as_of=utc(22), revision="indigirka", receipts=bundle.receipts)
        result = solve_event_replan(data)
        self.assertEqual(result.baseline.delivered_kg, 50_000)
        critical = result.plans[0]
        self.assertEqual((critical.delivered_kg, critical.direct_cost_rub), (90_000, 300_000))
        transfer = next(move for move in critical.moves if move.path_id == "lighter")
        self.assertEqual([action.operation for action in transfer.actions], ["sail", "transfer", "sail"])
        self.assertEqual({booking.resource_id for booking in transfer.reservations}, {
            "demo-feeder", "demo-crane", "demo-barge", "demo-tug",
        })
        self.assertEqual(critical.latest_start, utc(22, "22:00:00"))
        unknown = next(check for check in result.trips if check.path_id == "unsurveyed")
        self.assertEqual(unknown.status, "conditional")
        self.assertEqual(unknown.leg_limits[-1].segment, "demo-unsurveyed")

    def test_economics_compare_approved_and_proposed_on_the_same_input(self):
        result = solve_event_replan(self.yana_input())
        plan = result.plans[0]
        self.assertEqual((result.baseline.direct_cost_rub, result.baseline.shortfall_cost_rub), (101_000, 1_620_000))
        self.assertEqual((plan.direct_cost_rub, plan.shortfall_cost_rub), (169_000, 420_000))
        effect = next(item for item in result.effects if item.strategy == plan.strategy)
        self.assertEqual(effect.modeled_effect_rub, 1_132_000)
        self.assertIsNone(effect.confirmed_cost_rub)

    def test_downstream_approach_can_set_latest_start_for_the_chain(self):
        bundle = Bundle.model_validate_json((DATA / "demo-indigirka-coal-v1.json").read_text())
        case = prepare_carrier_case(bundle, DATA)
        data = case.make_input(as_of=utc(21), revision="long-approach", receipts=bundle.receipts)
        tug = next(resource for resource in data.fleet if resource.id == "demo-tug")
        tug.approach_h = 60
        tug.available = Period(start=utc(21), end=tug.available.end)
        result = solve_event_replan(data)
        move = next(move for move in result.plans[0].moves if move.path_id == "lighter")
        self.assertEqual(move.latest_start, utc(21, "06:00:00"))
        self.assertIn("demo-tug", [r.resource_id for r in move.reservations if r.start == utc(22, "06:00:00")])

    def test_policy_prices_use_the_same_tonnage(self):
        data = self.yana_input().model_copy(deep=True)
        for demand in data.manifest.demands[:2]:
            demand.shipment.mass_kg = 1000
            demand.shipment.volume_m3 = 2
            demand.planned_kg = 1000
        data.as_of = utc(22)
        result = solve_event_replan(data)
        self.assertEqual([plan.delivered_kg for plan in result.plans], [5000, 2000, 5000])
        self.assertEqual([plan.delivered_kg for plan in result.same_volume_plans], [5000, 5000, 5000])

    def test_one_fixed_plan_is_evaluated_under_every_known_scenario(self):
        data = self.yana_input()
        but_later = utc(22, "02:00:01")
        condition = DepthCondition(
            segment=data.trips[0].path.legs[0].segment,
            validity=Period(start=utc(22), end=utc(26)),
            known_at=data.as_of, source_ref="Учебный сценарий", depth_cm=93,
        )
        stress = OperatingScenario(
            scenario_id="stress", weight=1, weather_release_id="archive-release",
            known_at=data.as_of, calibration_status="synthetic", conditions=[condition],
        )
        fair = stress.model_copy(update={"scenario_id": "fair", "weight": 3, "conditions": []})
        future = stress.model_copy(update={"scenario_id": "late", "known_at": but_later})
        result = solve_event_replan(data.model_copy(update={"scenarios": [stress, fair, future]}))
        plan = result.plans[0]
        self.assertEqual(plan.delivered_kg, 8000)
        self.assertEqual([value.scenario_id for value in plan.scenario_costs], ["stress", "fair"])
        self.assertEqual([value.delivered_kg for value in plan.scenario_costs], [0, 8000])
        self.assertEqual(plan.shortfall_cost_rub, 1_020_000)
        gated = stress.model_copy(update={"use_for_dispatch": True})
        constrained = solve_event_replan(data.model_copy(update={"scenarios": [gated]}))
        self.assertEqual(constrained.plans[0].delivered_kg, 1000)

    def test_unconfirmed_wind_does_not_count_as_arrival_in_future_scenario(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        mandatory_wind = DepthCondition(
            segment=leg.segment,
            validity=Period(start=leg.start, end=utc(23, "01:00:00")),
            known_at=data.as_of, source_ref="Часть прогноза", wind_m_s=4, wind_limit_m_s=8,
        )
        stress = OperatingScenario(
            scenario_id="partial-wind", weight=1, weather_release_id="archive-release",
            known_at=data.as_of, calibration_status="synthetic", conditions=[mandatory_wind],
        )
        result = solve_event_replan(data.model_copy(update={"scenarios": [stress]}))
        plan = result.plans[0]
        self.assertEqual(plan.delivered_kg, 8000)
        self.assertEqual(plan.scenario_costs[0].delivered_kg, 0)
        self.assertEqual(plan.scenario_costs[0].unconfirmed_kg, 8000)
        self.assertEqual(plan.shortfall_cost_rub, 2_820_000)
        legacy = solve_event_replan(data.model_copy(update={"scenarios": [stress]}), legacy_v2=True).plans[0]
        self.assertEqual(legacy.scenario_costs[0].delivered_kg, 8000)
        self.assertNotIn("unconfirmed_kg", legacy.scenario_costs[0].model_dump())

    def test_joint_stock_use_explains_why_freight_is_left(self):
        data = self.yana_input()
        shipment = data.manifest.demands[0].shipment
        result = solve_event_replan(data.model_copy(update={
            "stock_kg_by_node": {shipment.lot: {shipment.origin: 4000, "another-wharf": 4000}},
        }))
        row = result.plans[0].rows[0]
        self.assertEqual(row.delivered_kg, 4000)
        self.assertTrue(any("запас партии" in reason for reason in row.reasons), row.reasons)

    def test_versioned_spec_can_select_another_lots_path_rules(self):
        bundle = Bundle.model_validate_json((DATA / "demo-indigirka-coal-v1.json").read_text())
        spec = json.loads((DATA / "carrier/demo-indigirka-coal-v1.json").read_text())
        shipment = bundle.shipment
        spec["approved_paths"] = {shipment.lot: "lighter"}
        spec["trips"] = [t for t in spec["trips"] if t["path_id"] == "lighter"]
        spec["trips"][0].update(reserve=False, allowed_lots=[shipment.lot], per_lot_cap_kg={shipment.lot: 30000})
        spec["stock_independent_reserve"] = False
        with TemporaryDirectory() as work:
            folder = Path(work) / "carrier"
            folder.mkdir()
            (folder / f"{bundle.id}.json").write_text(json.dumps(spec))
            case = prepare_carrier_case(bundle, Path(work))
        data = case.make_input(as_of=utc(22), revision="explicit-manifest", receipts=bundle.receipts)
        result = solve_event_replan(data)
        self.assertEqual(case.manifest.approved_paths[shipment.lot], "lighter")
        self.assertEqual(result.baseline.delivered_kg, 30_000)
        self.assertEqual(result.plans[0].delivered_kg, 30_000)

    def test_committed_move_is_kept_and_its_mass_is_not_dispatched_twice(self):
        data = self.yana_input()
        selected = solve_event_replan(data).plans[0].moves[0]
        result = solve_event_replan(data.model_copy(update={"locked_moves": [selected]}))
        critical = result.plans[0]
        self.assertEqual(critical.delivered_kg, 8000)
        self.assertEqual(critical.retained_moves, [selected])
        self.assertEqual([move.path_id for move in critical.moves], ["yana-reserve"])
        self.assertEqual(critical.direct_cost_rub, 68_000)

    def test_future_closure_changes_consequences_of_retained_voyage(self):
        data = self.yana_input()
        committed = solve_event_replan(data).plans[0].moves[0]
        stress = OperatingScenario(
            scenario_id="future-shallow", weight=1, weather_release_id="archive-release",
            known_at=data.as_of, calibration_status="synthetic",
            conditions=[DepthCondition(
                segment=committed.actions[0].segment,
                validity=Period(start=committed.actions[0].start, end=committed.actions[0].end),
                known_at=data.as_of, source_ref="Учебный сценарий", depth_cm=93,
            )],
        )
        result = solve_event_replan(data.model_copy(update={"locked_moves": [committed], "scenarios": [stress]}))
        plan = result.plans[0]
        self.assertEqual(plan.retained_moves, [committed])
        self.assertEqual(plan.delivered_kg, 8000)
        self.assertEqual(plan.scenario_costs[0].delivered_kg, 4000)
        self.assertEqual(plan.scenario_costs[0].shortfall_cost_rub, 1_620_000)

    def test_retained_draft_uses_booked_mass_after_obligation_reconciliation(self):
        data = self.yana_input()
        committed = solve_event_replan(data).plans[0].moves[0]
        open_assignment = committed.assignments[0].model_copy(update={"kg": 3000})
        retained = committed.model_copy(update={"kg": 3000, "booked_kg": committed.kg, "assignments": [open_assignment]})
        stress = OperatingScenario(
            scenario_id="future-shallow", weight=1, weather_release_id="archive-release",
            known_at=data.as_of, calibration_status="synthetic",
            conditions=[DepthCondition(
                segment=committed.actions[0].segment,
                validity=Period(start=committed.actions[0].start, end=committed.actions[0].end),
                known_at=data.as_of, source_ref="Учебный сценарий", depth_cm=102,
            )],
        )
        result = solve_event_replan(data.model_copy(update={"locked_moves": [retained], "scenarios": [stress]}))
        plan = result.plans[0]
        self.assertEqual(plan.delivered_kg, 7000)
        self.assertEqual(plan.scenario_costs[0].delivered_kg, 4000)

    def test_stock_at_another_node_cannot_be_loaded_at_the_old_origin(self):
        data = self.yana_input()
        lot = data.manifest.demands[0].shipment.lot
        result = solve_event_replan(data.model_copy(update={
            "stock_kg_by_node": {lot: {"different-wharf": 8000}},
        }))
        self.assertEqual(result.plans[0].critical_shortfall_kg, 8000)
        self.assertTrue(any("нет доступного остатка" in reason for reason in result.plans[0].rows[0].reasons))

    def test_fully_received_lot_has_an_empty_location_map(self):
        data = self.yana_input()
        shipment = data.manifest.demands[0].shipment
        final = Receipt(node=shipment.point, point=shipment.point, cargo=shipment.cargo,
                        act_id="full-receipt", lot=shipment.lot, kind="final", kg=shipment.mass_kg,
                        occurred_at=data.as_of, known_at=data.as_of)
        result = solve_event_replan(data.model_copy(update={
            "receipts": [final], "stock_kg_by_node": {shipment.lot: {}},
        }))
        self.assertEqual(result.baseline.rows[0].requested_kg, 0)
        self.assertEqual(result.baseline.rows[0].remaining_kg, 0)

    def test_even_a_partial_ice_bulletin_requires_clearance(self):
        data = self.yana_input()
        segment = data.trips[0].path.legs[0].segment
        report = Evidence(
            kind="forecast", segment=segment, measure="Первые плавучие формы льда",
            unit="date", value="23 сентября", issued_at=data.as_of, known_at=data.as_of,
            period=Period(start=utc(23, "01:00:00"), end=utc(23, "02:00:00")),
            source_ref="Ледовый бюллетень", quality="official",
        )
        result = solve_event_replan(data.model_copy(update={"reports": [report]}))
        self.assertEqual(result.plans[0].delivered_kg, 4000)
        self.assertEqual(result.trips[0].status, "conditional")
        self.assertEqual(result.trips[0].leg_limits[-1].source_ref, report.source_ref)

    def test_wind_dispatch_limit_requires_coverage_of_the_entire_passage(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        partial = DepthCondition(
            segment=leg.segment,
            validity=Period(start=leg.start, end=utc(23, "01:00:00")),
            known_at=data.as_of, source_ref="Часть прогноза", wind_m_s=4, wind_limit_m_s=8,
        )
        scenario = OperatingScenario(
            scenario_id="partial-wind", weight=1, weather_release_id="archive-release",
            known_at=data.as_of, calibration_status="synthetic", conditions=[partial],
            use_for_dispatch=True,
        )
        result = solve_event_replan(data.model_copy(update={"scenarios": [scenario]}))
        self.assertEqual(result.status, "conditional")
        self.assertTrue(any(limit.limit_kind == "wind" and limit.status == "unknown"
                            for limit in result.trips[0].leg_limits))

    def test_pilot_estimate_has_units_and_sums_to_published_budget(self):
        estimate = project("pilot", 200)
        self.assertEqual(estimate.reference_cohort_t, 200)
        self.assertEqual(estimate.it_cost_rub, sum(item.quantity * item.rate_rub for item in estimate.budget_items))


if __name__ == "__main__":
    unittest.main()

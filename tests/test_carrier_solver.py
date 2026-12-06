import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.decision import Bundle, Evidence, Period, Receipt
from contracts.event_replan import DepthCondition, OperatingScenario
from logistics.evaluation.economics import project
from logistics.routing.event_constraints import assess_path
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
        self.assertEqual(result.hard_floor_kg, {1: 1000, 2: 1000})
        self.assertEqual({
            plan.strategy: (plan.delivered_kg, plan.remaining_kg, plan.acceptance_at,
                            plan.direct_cost_rub, plan.shortfall_cost_rub, plan.total_cost_rub)
            for plan in result.plans
        }, {
            "critical": (5000, 0, utc(23, "12:00:00"), 115_000, 0, 115_000),
            "direct_cost": (2000, 3000, utc(23, "12:00:00"), 73_000, 60_000, 133_000),
            "total_cost": (5000, 0, utc(23, "12:00:00"), 115_000, 0, 115_000),
        })
        self.assertEqual(result.comparison_volume_kg, 5000)
        self.assertEqual([(plan.delivered_kg, plan.direct_cost_rub) for plan in result.same_volume_plans],
                         [(5000, 115_000)] * 3)
        self.assertEqual({effect.strategy: effect.modeled_effect_rub for effect in result.effects},
                         {"critical": 6000, "direct_cost": -12_000, "total_cost": 6000})

    def test_depth_forecast_applies_only_to_its_reach_validity_and_cutoff(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        condition = DepthCondition(
            segment=leg.segment, validity=Period(start=leg.start, end=utc(23, "01:00:00")),
            known_at=data.as_of, source_ref="Прогноз на первый час", depth_cm=93,
        )
        dispatch = OperatingScenario(
            scenario_id="partial-depth", weight=1, known_at=data.as_of,
            calibration_status="synthetic", conditions=[], use_for_dispatch=True,
        )
        cases = (
            ("without", [], (8000, 7000, 169_000, 589_000)),
            ("partial", [condition], (4000, 11000, 68_000, 1_688_000)),
            ("full", [condition.model_copy(update={"validity": Period(start=leg.start, end=leg.end)})],
             (4000, 11000, 68_000, 1_688_000)),
            ("neighbor", [condition.model_copy(update={"segment": "Соседний участок"})],
             (8000, 7000, 169_000, 589_000)),
            ("future", [condition.model_copy(update={"known_at": utc(22, "02:00:01")})],
             (8000, 7000, 169_000, 589_000)),
        )
        for label, conditions, expected in cases:
            with self.subTest(case=label):
                result = solve_event_replan(data.model_copy(update={
                    "scenarios": [dispatch.model_copy(update={"conditions": conditions})],
                }))
                plan = next(plan for plan in result.plans if plan.strategy == "critical")
                self.assertEqual((plan.delivered_kg, plan.remaining_kg, plan.direct_cost_rub, plan.total_cost_rub), expected)
                if label == "partial":
                    self.assertEqual([move.path_id for move in plan.moves], ["yana-reserve"])
                    check = next(check for check in result.trips if check.path_id == "yana-shared-voyage")
                    depths = [limit for limit in check.leg_limits if limit.limit_kind == "depth"]
                    self.assertEqual([(limit.start, limit.end, limit.depth_cm) for limit in depths], [
                        (leg.start, condition.validity.end, 93), (condition.validity.end, leg.end, 104),
                    ])
                    self.assertEqual(depths[0].source_ref, condition.source_ref)
                    self.assertEqual(depths[0].known_at, data.as_of)
                    self.assertEqual((check.event_id, check.event_source_ref), (None, None))
                    self.assertEqual(check.leg_limits[check.limiting_depth_index], depths[0])
                    self.assertEqual(check.reference_sounding, data.events[-1])

    def test_adjacent_soundings_cover_the_leg_and_explain_the_assigned_load(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        boundary = utc(23, "01:00:00")
        first = data.events[-1].model_copy(update={
            "validity": Period(start=leg.start, end=boundary), "source_ref": "Первый промер",
        })
        second = first.model_copy(update={
            "event_id": "second-sounding", "validity": Period(start=boundary, end=data.events[-1].validity.end),
            "depth_cm": 103.5, "source_ref": "Второй промер",
        })
        result = solve_event_replan(data.model_copy(update={"events": [first, second]}))
        trip = next(t for t in result.trips if t.path_id == "yana-shared-voyage")
        self.assertEqual((trip.limiting_depth_index, trip.event_id, trip.event_source_ref),
                         (1, second.event_id, second.source_ref))
        shared = next(move for move in result.plans[0].moves if move.path_id == "yana-shared-voyage")
        self.assertEqual(shared.kg, 4000)
        self.assertEqual([(limit.start, limit.end, limit.source_ref, limit.depth_cm,
                           limit.required_depth_cm, limit.spare_cm) for limit in shared.leg_limits], [
            (leg.start, boundary, "Первый промер", 104, 103.2, 0.8),
            (boundary, leg.end, "Второй промер", 103.5, 103.2, 0.3),
        ])
        for limit in shared.leg_limits:
            self.assertEqual((limit.leg_start, limit.leg_end), (leg.start, leg.end))
        self.assertEqual([(action.start, action.end) for action in shared.actions], [(leg.start, leg.end)])

    def test_historical_preview_keeps_the_pre_upgrade_result_digest(self):
        from arcticflow.monitoring.carrier_ledger import digest
        from arcticflow.monitoring.carrier_replay import calculate_preview

        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        condition = DepthCondition(
            segment=leg.segment, validity=Period(start=leg.start, end=utc(23, "01:00:00")),
            known_at=data.as_of, source_ref="Прогноз на первый час", depth_cm=93,
        )
        scenario = OperatingScenario(
            scenario_id="partial-depth", weight=1, known_at=data.as_of,
            calibration_status="synthetic", conditions=[condition], use_for_dispatch=True,
        )
        after = data.model_copy(update={"revision": "partial-depth", "scenarios": [scenario]})
        # Digest of the full Preview on audit commit 5ffb9dd, where the short forecast was ignored.
        expected = "3d7d88f91995f748e290b0c5864dd810dafb4f9378110dc9c502a57b390f6cbb"
        for algorithm in ("carrier-exact-v2", "carrier-exact-v3"):
            with self.subTest(algorithm=algorithm):
                archived = calculate_preview(data, after, None, algorithm=algorithm)
                self.assertEqual(digest(archived.model_dump(mode="json")), expected)
        # Capture the old attribution and whole-leg weather intervals on 842c797.
        weather = condition.model_copy(update={"wind_m_s": 12, "wind_limit_m_s": 8, "ice_status": "limited"})
        combined = after.model_copy(update={"scenarios": [scenario.model_copy(update={"conditions": [weather]})]})
        for algorithm in ("carrier-exact-v4", "carrier-seasonal-v5"):
            with self.subTest(algorithm=algorithm):
                archived = calculate_preview(data, combined, None, algorithm=algorithm)
                self.assertEqual(digest(archived.model_dump(mode="json")),
                                 "cfd65ce113948f2d1a5b73723300f108c87e1560553fdc062f5aef78857c956d")
        current = calculate_preview(data, after, None)
        self.assertEqual(current.after.plans[0].delivered_kg, 4000)

    def test_forecast_does_not_replace_missing_mandatory_sounding(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        boundary, resumed = utc(23, "01:00:00"), utc(23, "02:00:00")
        first = data.events[-1].model_copy(update={"validity": Period(start=leg.start, end=boundary)})
        last = first.model_copy(update={
            "event_id": "later-interval", "validity": Period(start=resumed, end=data.events[-1].validity.end),
        })
        full_forecast = DepthCondition(
            segment=leg.segment, validity=Period(start=leg.start, end=leg.end),
            known_at=data.as_of, source_ref="Прогноз на всё плечо", depth_cm=135,
        )
        dispatch = OperatingScenario(
            scenario_id="depth-without-basis", weight=1, known_at=data.as_of,
            calibration_status="synthetic", conditions=[full_forecast], use_for_dispatch=True,
        )
        resources = {resource.id: resource for resource in data.fleet}
        for events, expected in (([], (leg.start, leg.end)), ([first, last], (boundary, resumed))):
            with self.subTest(soundings=len(events)):
                limits = assess_path(data.model_copy(update={"events": events}), data.trips[0], resources, dispatch)
                self.assertTrue(limits.unknown_depth)
                missing = [limit for limit in limits.limits if limit.limit_kind == "depth" and limit.status == "unknown"]
                self.assertEqual([(limit.start, limit.end) for limit in missing], [expected])
                self.assertIsNone(missing[0].depth_cm)
                self.assertIn("промер", missing[0].reason.lower())

    def test_partial_depth_bound_can_exclude_a_leg_with_unknown_depth_elsewhere(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        hour = Period(start=leg.start, end=utc(23, "01:00:00"))
        for observed, depth, indivisible, status in (
            (True, 93, False, "excluded"),
            (False, 93, False, "excluded"),
            (False, 99, False, "conditional"),
            (False, 99, True, "excluded"),
        ):
            with self.subTest(observed=observed, depth=depth, indivisible=indivisible):
                events = [data.events[-1].model_copy(update={"depth_cm": depth, "validity": hour})] if observed else []
                forecast = DepthCondition(segment=leg.segment, validity=hour, known_at=data.as_of,
                                          source_ref="Прогноз на час", depth_cm=depth)
                scenarios = [] if observed else [OperatingScenario(
                    scenario_id="partial", known_at=data.as_of, weight=1, use_for_dispatch=True,
                    calibration_status="synthetic", conditions=[forecast],
                )]
                lots = [d.shipment.lot for d in data.manifest.demands] if indivisible else []
                result = solve_event_replan(data.model_copy(update={
                    "events": events, "scenarios": scenarios, "indivisible_lots": lots,
                }))
                check = next(t for t in result.trips if t.path_id == "yana-shared-voyage")
                self.assertEqual(check.status, status)
                self.assertEqual(check.leg_limits[1].status, "unknown")
                if not observed:
                    self.assertIsNone(check.leg_limits[0].depth_cm)
                    self.assertEqual(check.leg_limits[0].status, "unknown")
                    self.assertEqual(check.leg_limits[0].source_ref, forecast.source_ref)
                    self.assertEqual(check.leg_limits[0].max_kg, 357 if depth == 93 else 2500)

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

    def test_retained_booking_stays_held_when_current_dispatch_depth_fails(self):
        data = self.yana_input()
        selected = solve_event_replan(data).plans[0].moves[0]
        leg = data.trips[0].path.legs[0]
        hour = Period(start=leg.start, end=utc(23, "01:00:00"))
        shallow = DepthCondition(segment=leg.segment, validity=hour, known_at=data.as_of,
                                 source_ref="Прогноз на час", depth_cm=93)
        dispatch = OperatingScenario(
            scenario_id="dispatch", known_at=data.as_of, weight=1, use_for_dispatch=True,
            calibration_status="synthetic", conditions=[shallow],
        )
        input_at_cutoff = data.model_copy(update={"locked_moves": [selected], "scenarios": [dispatch]})
        result = solve_event_replan(input_at_cutoff)
        critical = result.plans[0]
        self.assertEqual((critical.delivered_kg, critical.remaining_kg, critical.total_cost_rub), (4000, 11000, 1_688_000))
        self.assertEqual([(m.path_id, m.kg) for m in critical.moves], [("yana-reserve", 4000)])
        retained, = critical.retained_moves
        self.assertEqual(retained.reservations, selected.reservations)
        self.assertEqual(retained.assignments, selected.assignments)
        limit = retained.leg_limits[0]
        self.assertEqual((limit.start, limit.end, limit.leg_start), (hour.start, hour.end, leg.start))
        self.assertEqual((limit.depth_cm, limit.required_depth_cm, limit.spare_cm), (93, 103.2, -10.2))
        self.assertEqual(limit.source_ref, shallow.source_ref)
        legacy = solve_event_replan(input_at_cutoff, legacy_full_leg_depth=True).plans[0]
        self.assertEqual(legacy.delivered_kg, 8000)
        self.assertEqual(legacy.retained_moves, [selected])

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

    def test_weather_restrictions_use_only_the_intersection_with_the_passage(self):
        data = self.yana_input()
        leg = data.trips[0].path.legs[0]
        four, five = utc(23, "04:00:00"), utc(23, "05:00:00")
        conditions = []
        for start, end, speed in ((utc(22), four, 3), (four, five, 12), (five, utc(24), 4)):
            conditions.append(DepthCondition(
                segment=leg.segment, validity=Period(start=start, end=end), known_at=data.as_of,
                source_ref=f"Условия {speed}", wind_source_ref=f"Ветер {speed}", wind_m_s=speed, wind_limit_m_s=8,
            ))
        ice = DepthCondition(segment=leg.segment, validity=conditions[1].validity, known_at=data.as_of,
                             source_ref="Ледовый выпуск", ice_status="limited", status="scenario")
        for kind, rows, source in (("wind", conditions, "Ветер 12"), ("ice", [ice], ice.source_ref)):
            with self.subTest(kind=kind):
                scenario = OperatingScenario(scenario_id=kind, weight=1, known_at=data.as_of,
                                             calibration_status="synthetic", conditions=rows, use_for_dispatch=True)
                trip = solve_event_replan(data.model_copy(update={"scenarios": [scenario]})).trips[0]
                self.assertEqual(trip.status, "excluded")
                limits = [row for row in trip.leg_limits if row.limit_kind == kind]
                self.assertEqual([(r.start, r.end, r.source_ref, r.known_at) for r in limits if r.max_kg == 0],
                                 [(four, five, source, data.as_of)])
                self.assertTrue(all((r.leg_start, r.leg_end) == (leg.start, leg.end) for r in limits))
                if kind == "wind":
                    self.assertEqual([(r.start, r.end) for r in limits],
                                     [(leg.start, four), (four, five), (five, leg.end)])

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
        gaps = [limit for limit in result.trips[0].leg_limits
                if limit.limit_kind == "wind" and limit.status == "unknown"]
        self.assertEqual([(g.start, g.end, g.source_ref) for g in gaps], [(partial.validity.end, leg.end, None)])

    def test_pilot_estimate_has_units_and_sums_to_published_budget(self):
        estimate = project("pilot", 200)
        self.assertEqual(estimate.reference_cohort_t, 200)
        self.assertEqual(estimate.it_cost_rub, sum(item.quantity * item.rate_rub for item in estimate.budget_items))


if __name__ == "__main__":
    unittest.main()

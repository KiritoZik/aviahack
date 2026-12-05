import unittest

from contracts.decision import Bundle, Receipt
from logistics.routing.allocation import _remaining
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import prepare_carrier_case

from arcticflow.monitoring.facts import available_stock, lot_states
import test_carrier_api as carrier_tests
import test_event_replan as replay_tests


class CommitmentIntegrityTests(unittest.TestCase):
    def test_imported_receipt_for_wrong_recipient_is_ignored_everywhere(self):
        cutoff = replay_tests.utc(22)
        source = replay_tests.DATA / "yana-food-v2.json"
        bundle = Bundle.model_validate_json(source.read_bytes())
        shipment = bundle.shipment
        wrong = Receipt(
            node=shipment.point, act_id="unrelated-recipient", lot=shipment.lot,
            point="wrong-point", cargo=shipment.cargo, kind="final", kg=2000,
            occurred_at=cutoff, known_at=cutoff,
        )
        bundle = bundle.model_copy(update={"receipts": [*bundle.receipts, wrong]})
        row = lot_states(bundle, cutoff, shipment.point, shipment.cargo)[0]
        self.assertEqual(row.accepted_kg, 0)
        self.assertEqual(row.remaining_kg, _remaining(shipment, bundle.receipts))

    def test_foreign_transfer_does_not_move_current_manifest_hold(self):
        source = replay_tests.DATA / "demo-indigirka-coal-v1.json"
        bundle = Bundle.model_validate_json(source.read_bytes())
        case = prepare_carrier_case(bundle, replay_tests.DATA)
        cutoff = replay_tests.utc(22)
        plan = solve_event_replan(case.make_input(
            as_of=cutoff, revision="test-hold", receipts=bundle.receipts
        )).plans[0]
        move = next(move for move in plan.moves if move.path_id == "lighter")
        shipment = bundle.shipment
        later = replay_tests.utc(25)
        transfer = next(action for action in move.actions if action.operation == "transfer")
        imported = Receipt(
            node=transfer.origin, act_id="actual-other-cargo", lot=shipment.lot,
            point=shipment.point, cargo=shipment.cargo, kind="transfer", kg=3000,
            occurred_at=transfer.end, known_at=transfer.end,
        )
        bundle = bundle.model_copy(update={"receipts": [*bundle.receipts, imported]})
        foreign = {
            "scenario_id": "unrelated-manifest", "lot_id": shipment.lot,
            "kind": "transfer", "node": transfer.origin, "path_id": move.path_id, "accepted_kg": 1000,
        }
        now = lot_states(bundle, later)[0].locations_kg
        self.assertEqual(now[transfer.origin], 3000)
        current = available_stock(bundle, later, [move], case.trips, [foreign])[shipment.lot]
        self.assertEqual(current[transfer.origin], 3000)

    def test_document_can_report_arrival_and_final_receipt_as_distinct_operations(self):
        tests = carrier_tests.CarrierApiTests()
        self.addCleanup(tests.doCleanups)
        tests.setUp()
        sounding = tests.post("/events", tests.demo["observation"])
        run = tests.planning_run(tests.snapshot(tests.demo["as_of"], sounding["id"]))
        decision = tests.post("/decisions", {
            "planning_run_id": run["id"], "strategy": "critical", "reason": "Проверка документа",
        })
        data = tests.act(decision, source_ref="единый документ")
        arrival = tests.post("/execution-events", {
            **data, "kind": "arrival", "path_id": "yana-shared-voyage", "node": "ust-kuyga",
            "occurred_at": "2026-09-23T11:00:00Z", "published_at": "2026-09-23T11:00:00Z",
            "known_at": "2026-09-23T11:00:00Z",
        })
        final = tests.post("/execution-events", {**data, "path_id": "yana-shared-voyage"})
        self.assertNotEqual(arrival["id"], final["id"])
        self.assertEqual(tests.post("/execution-events", {**data, "path_id": "yana-shared-voyage"}), final)


    def test_late_import_reconciles_future_indigirka_load_without_releasing_bookings(self):
        tests = carrier_tests.CarrierApiTests()
        self.addCleanup(tests.doCleanups)
        tests.setUp()
        scenario = "demo-indigirka-coal-v1"
        initial = tests.post("/snapshots", {"scenario_id": scenario, "as_of": "2026-09-22T00:00:00Z"})
        run = tests.planning_run(initial)
        decision = tests.post("/decisions", {
            "planning_run_id": run["id"], "strategy": "critical", "reason": "Проверка позднего акта",
        })
        later = tests.post("/snapshots", {"scenario_id": scenario, "as_of": "2026-09-23T00:00:00Z"})
        updated = tests.planning_run(later)["preview"]["after"]["baseline"]
        active = {move["path_id"]: move for move in updated["retained_moves"]}
        original = {move["path_id"]: move for move in decision["plan"]["moves"]}
        self.assertEqual(updated["rows"][0]["requested_kg"], 80_000)
        self.assertEqual(sum(move["kg"] for move in active.values()), 80_000)
        self.assertEqual([active[path]["kg"] for path in ("lighter", "direct")], [40_000, 40_000])
        for path, move in active.items():
            self.assertEqual(move["reservations"], original[path]["reservations"])
        self.assertEqual(tests.planning_run(initial), run)


if __name__ == "__main__":
    unittest.main()

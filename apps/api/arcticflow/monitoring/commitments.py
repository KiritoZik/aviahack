from collections import Counter
from datetime import UTC, datetime

from contracts.decision import Booking
from contracts.event_replan import EventMove
from logistics.routing.paths import ResourceUse, booked_position_conflict
from fastapi import HTTPException
from sqlalchemy import select

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.facts import shipments, with_executions


def mandatory_moves(connection, bundle, cutoff, executions):
    """Keep booked assignments until final receipt. An act covers one decision's freight."""
    result = []
    scenario_id = bundle.id
    visible = with_executions(bundle, executions, cutoff)
    cargo = shipments(visible)
    open_mass = {lot: shipment.mass_kg for lot, shipment in cargo.items()}
    for doc in visible.receipts:
        if doc.lot in cargo and doc.kind == "final" and doc.point == doc.node:
            open_mass[doc.lot] -= doc.kg
    signed = {(r["lot_id"], r["source_ref"]) for r in executions if r.get("scenario_id", "yana-food-v2") == scenario_id and r.get("kind", "final") == "final"}
    docs = {(r.lot, r.act_id): r for r in visible.receipts if r.kind == "final" and r.point == r.node
            and max(r.known_at, r.occurred_at) <= cutoff and (r.lot, r.act_id) not in signed}
    amounts = {key: doc.kg for key, doc in docs.items()}
    for decision in sorted(ledger.decisions(connection), key=lambda row: (row["as_of"], row["id"])):
        if decision.get("scenario_id", "yana-food-v2") != scenario_id or datetime.fromisoformat(decision["as_of"]) > cutoff:
            continue
        received = Counter()
        for row in executions:
            if row["decision_id"] == decision["id"] and row.get("kind", "final") == "final":
                for path, mass in (row.get("path_allocations_kg") or {row.get("path_id"): row["accepted_kg"]}).items():
                    received[path, row["lot_id"]] += mass
        for raw in sorted(decision["plan"]["moves"], key=lambda move: move["acceptance_at"]):
            move = EventMove.model_validate(raw)
            pending = []
            notes = []
            for assignment in move.assignments:
                remaining = assignment.kg
                for path in (move.path_id, None):
                    key = (path, assignment.lot)
                    taken = min(remaining, received[key])
                    remaining -= taken
                    received[key] -= taken
                for key, doc in docs.items():
                    if doc.lot == assignment.lot and doc.known_at > datetime.fromisoformat(decision["as_of"]) and doc.occurred_at >= move.acceptance_at:
                        taken = min(remaining, amounts[key])
                        remaining -= taken
                        amounts[key] -= taken
                if assignment.lot in open_mass:
                    cap = max(open_mass[assignment.lot], 0)
                    if remaining > cap:
                        sources = ", ".join(sorted(doc.act_id for doc in docs.values() if doc.lot == assignment.lot))
                        notes.append(f"{assignment.lot}: из назначения {remaining} кг осталось {cap} кг обязательства после сверки актов {sources}. Бронь сохранена.")
                        remaining = cap
                    open_mass[assignment.lot] -= remaining
                if remaining:
                    pending.append(assignment.model_copy(update={"kg": remaining}))
            if pending:
                mass = sum(a.kg for a in pending)
                result.append(move.model_copy(update={"assignments": pending, "kg": mass, "reconciliation_notes": notes,
                                                      "booked_kg": move.kg if mass != move.kg else None}))
    return result


def occupied_intervals(connection, as_of):
    """Include completed holds because their destination is the vessel's next position."""
    visible = {d["id"]: d for d in ledger.decisions(connection) if datetime.fromisoformat(d["as_of"]) <= as_of}
    if not visible:
        return {}
    holds = ledger.reservations
    result = {}
    endpoints = {}
    for decision in visible.values():
        for move in decision["plan"]["moves"]:
            actions = move.get("actions")
            if not actions:  # migrated decisions kept their original route in their snapshot
                frozen = ledger.read_record(connection, "snapshot", decision["snapshot_id"])
                actions = next((t["path"]["legs"] for t in frozen["after_input"]["trips"]
                                if t["path"]["id"] == move["path_id"]), [])
            for resource in {rid for leg in actions for rid in leg["resources"]}:
                legs = [leg for leg in actions if resource in leg["resources"]]
                endpoints[decision["id"], resource, datetime.fromisoformat(legs[-1]["end"])] = (legs[0]["origin"], legs[-1]["destination"])
    for row in connection.execute(select(holds).where(holds.c.decision_id.in_(visible))
                                  .order_by(holds.c.resource_id, holds.c.start, holds.c.decision_id)).mappings():
        start, end = row["start"], row["end"]
        start = start if start.tzinfo else start.replace(tzinfo=UTC)
        end = end if end.tzinfo else end.replace(tzinfo=UTC)
        origin, dest = endpoints.get((row["decision_id"], row["resource_id"], end), (None, None))
        result.setdefault(row["resource_id"], []).append(Booking(shipment_id=row["decision_id"],
            start=start, end=end, origin=origin, destination=dest))
    return result


def reserve_moves(connection, decision, inputs):
    holds = ledger.reservations
    all_bookings = occupied_intervals(connection, datetime.max.replace(tzinfo=UTC))
    fleet = {r.id: r for r in inputs.fleet}
    for move in decision.plan.moves:
        for period in move.reservations:
            resource = period.resource_id
            bookings = all_bookings.get(resource, [])
            if any(b.start < period.end and period.start < b.end for b in bookings):
                raise HTTPException(409, "carrier_resource_already_reserved")
            legs = [leg for leg in move.actions if resource in leg.resources]
            use = ResourceUse(period.start, period.end, legs[0].origin, legs[-1].destination)
            if booked_position_conflict(fleet[resource], use, bookings):
                raise HTTPException(409, "carrier_resource_position_conflict")
            connection.execute(holds.insert().values(decision_id=decision.id, resource_id=resource,
                                                      start=period.start, end=period.end))


def verify_unassigned_mass(connection, plan, inputs, bundle):
    """Include other decisions even if their dispatcher used a later cutoff."""

    end = datetime.max.replace(tzinfo=UTC)
    executions = ledger.executions(connection)
    known_bundle = with_executions(bundle, [], inputs.as_of)
    facts = with_executions(known_bundle, executions, end)
    booked = Counter()
    for move in [*mandatory_moves(connection, known_bundle, end, executions), *plan.moves]:
        for assignment in move.assignments:
            booked[assignment.lot] += assignment.kg
    for receipt in facts.receipts:
        if receipt.kind == "final" and receipt.node == receipt.point:
            booked[receipt.lot] += receipt.kg
    if any(booked[d.shipment.lot] > d.shipment.mass_kg for d in inputs.manifest.demands):
        raise HTTPException(409, "carrier_manifest_already_assigned")

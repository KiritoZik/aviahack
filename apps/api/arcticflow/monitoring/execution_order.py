"""Allocate each document to cargo that reached its recipient in time."""
from collections import Counter
from datetime import datetime

from fastapi import HTTPException

from arcticflow.monitoring.carrier_replay import ExecutionRequest
from arcticflow.monitoring.facts import lot_states, with_executions


def _time(row, field):
    return datetime.fromisoformat(row[field])


def verify_operation(inputs, decision, request, registered, shipment):
    paths = {trip.path.id: trip.path for trip in inputs.trips}
    moves = [m for m in decision.plan.moves if any(a.lot == shipment.lot for a in m.assignments)]
    masses = {m.path_id: sum(a.kg for a in m.assignments if a.lot == shipment.lot) for m in moves}
    node = request.node or shipment.point
    if request.path_id and request.path_id not in masses:
        raise HTTPException(422, "carrier_path_not_assigned")
    if request.kind in ("final", "arrival") and node != shipment.point:
        raise HTTPException(422, "carrier_wrong_recipient")
    if request.kind == "arrival":
        if not request.node or not request.path_id or request.occurred_at <= paths[request.path_id].legs[-1].start:
            raise HTTPException(422, "carrier_arrival_requires_final_leg")
        if request.accepted_kg > masses[request.path_id]:
            raise HTTPException(409, "carrier_arrival_exceeds_assignment")
        return node, {}, {}, {}

    arrivals = [r for r in registered if r.get("kind") == "arrival" and r["node"] == node]
    transfers = {}
    if request.kind == "transfer":
        if not request.node or node == shipment.point:
            raise HTTPException(422, "carrier_transfer_node_not_on_route")
        for path_id in masses:
            legs = paths[path_id].legs
            for index, leg in enumerate(legs[1:], 1):
                if leg.operation == "transfer" and leg.origin == node:
                    transfers[path_id] = (leg, legs[index - 1].origin)
        if not transfers or (request.path_id and request.path_id not in transfers):
            raise HTTPException(422, "carrier_transfer_node_not_on_route")

    def capacity(key, at, known):
        if request.kind == "transfer":
            if key not in transfers:
                return 0
            handling = transfers[key][0]
            if at >= handling.end:
                return masses[key]
            elapsed = max(0, (at - handling.start).total_seconds())
            return min(masses[key], int(elapsed * (handling.transfer_kg_h or 0) / 3600))
        if paths[key].legs[-1].end <= at:
            return masses[key]
        return max((r["accepted_kg"] for r in arrivals if r["path_id"] == key
                    and _time(r, "occurred_at") <= at and _time(r, "known_at") <= known), default=0)

    previous = [r for r in registered if r.get("kind", "final") == request.kind and (r.get("node") or shipment.point) == node]
    new = request.model_dump(mode="json")
    claimed = Counter()
    assigned = {}
    # Revalidate later documents when a backdated act is inserted. Existing
    # allocations stay on their original paths, including early arrivals.
    ordered = sorted([*previous, new], key=lambda r: (
        _time(r, "occurred_at"), _time(r, "known_at"), r is new, r["source_ref"]))
    for index, row in enumerate(ordered):
        left = row["accepted_kg"]
        allocation = row.get("path_allocations_kg") or {}
        eligible = allocation.keys() if allocation else ([row["path_id"]] if row.get("path_id") else sorted(masses, key=lambda k: paths[k].legs[-1].end))
        for key in eligible:
            at = _time(row, "occurred_at")
            accessible = capacity(key, at, _time(row, "known_at"))
            if row is not new and "path_allocations_kg" not in row and request.kind == "final":
                # 0007 accepted after departure. Preserve that signed act as
                # assigned mass; the next act is validated against arrival.
                if paths[key].legs[0].start <= at:
                    accessible = masses[key]
            space = accessible - claimed[key]
            if row is new:
                # A backdated receipt may use only capacity still free at every
                # later signed allocation on this path, even if another path has room.
                committed = claimed[key]
                for later in ordered[index + 1:]:
                    amount_later = (later.get("path_allocations_kg") or {}).get(key, 0)
                    if amount_later:
                        committed += amount_later
                        later_capacity = capacity(key, _time(later, "occurred_at"), _time(later, "known_at"))
                        space = min(space, later_capacity - committed)
            amount = allocation.get(key, min(left, max(0, space)))
            if amount > space and amount:
                raise HTTPException(422, "carrier_acceptance_precedes_shipment")
            claimed[key] += amount
            left -= amount
            if row is new and amount:
                assigned[key] = amount
        if left:
            raise HTTPException(422, "carrier_acceptance_precedes_shipment")

    if request.kind == "transfer":
        # Previously signed final acts have immutable stock debits. Mass that
        # bypassed this transfer node cannot be moved there by a later document.
        for key in assigned:
            upstream = {paths[key].legs[0].origin}
            for leg in paths[key].legs:
                if leg.operation == "transfer" and leg.origin == node:
                    break
                upstream.add(leg.origin)
            bypassed = 0
            for final in registered:
                if final.get("kind", "final") != "final":
                    continue
                allocation = final.get("path_allocations_kg", {})
                if key not in allocation and (allocation or final.get("path_id") not in (None, key)):
                    continue
                path_mass = allocation.get(key, final["accepted_kg"])
                if key in final.get("path_debits_kg", {}):
                    stock = final["path_debits_kg"][key]
                else:
                    stock = final.get("debits_kg") or {paths[key].legs[0].origin: path_mass}
                bypassed += min(path_mass, sum(stock.get(origin, 0) for origin in upstream))
            if bypassed + claimed[key] > masses[key]:
                raise HTTPException(409, "carrier_transfer_conflicts_with_final_act")

    debits = Counter()
    path_debits = {}
    for key, amount in assigned.items():
        path = paths[key]
        path_debits[key] = {}
        if request.kind == "transfer":
            path_debits[key][transfers[key][1]] = amount
            debits[transfers[key][1]] += amount
            continue
        # A final act can close an entire trip even if its intermediate act
        # was never registered. Drain only stock documented on this route.
        for leg in reversed(path.legs):
            if leg.operation != "transfer":
                continue
            available = sum((r.get("path_allocations_kg") or {}).get(key, 0) for r in registered
                            if r.get("kind") == "transfer" and r["node"] == leg.origin
                            and _time(r, "occurred_at") <= request.occurred_at and _time(r, "known_at") <= request.known_at)
            used = sum((r.get("path_debits_kg", {}).get(key) or r.get("debits_kg") or {}).get(leg.origin, 0) for r in previous
                       if key in (r.get("path_allocations_kg") or {}))
            take = min(amount, max(0, available - used))
            if take:
                path_debits[key][leg.origin] = take
                debits[leg.origin] += take
                amount -= take
        if amount:
            path_debits[key][path.legs[0].origin] = amount
            debits[path.legs[0].origin] += amount
    return node, dict(assigned), dict(debits), path_debits

def unaccepted_assignment(decision, lot_id, registered):
    assigned = sum(a.kg for m in decision.plan.moves for a in m.assignments if a.lot == lot_id)
    return assigned - sum(r["accepted_kg"] for r in registered if r.get("kind", "final") == "final")


def verify_stock(bundle, related, event):
    """Check stock at insertion and all later boundaries a backdated document can affect."""
    known = _time(event, "known_at")
    cuts = {known, *(r.known_at for r in bundle.receipts if r.lot == event["lot_id"] and r.known_at >= known),
            *(_time(r, "known_at") for r in related if _time(r, "known_at") >= known)}
    for cut in cuts:
        try:
            lot_states(with_executions(bundle, [*related, event], cut), cut)
        except ValueError as exc:
            raise HTTPException(409, "carrier_stock_insufficient") from exc


def acceptance_limit(inputs, decision, bundle, related, lot_id, as_of, occurred_at, known_at=None):
    """Maximum final receipt using only documents visible at the selected cutoff."""
    shipment = next((d.shipment for d in inputs.manifest.demands if d.shipment.lot == lot_id), None)
    if shipment is None:
        raise HTTPException(422, "carrier_lot_not_in_decision")
    known = known_at or max(occurred_at, as_of)
    if known < occurred_at or min(as_of, occurred_at) < decision.as_of:
        return 0
    visible = with_executions(bundle, related, as_of)
    balance = next((r for r in lot_states(visible, as_of) if r.lot_id == lot_id), None)
    if balance is None:
        return 0
    registered = [r for r in related if r["decision_id"] == decision.id]
    upper = min(balance.remaining_kg, unaccepted_assignment(decision, lot_id, registered))
    # Reuse the write path for arrivals, intermediate stock and allocations to paths.
    # Usually the entire upper bound fits. On constrained paths feasibility is monotone in kg.
    documents = {r.act_id for r in visible.receipts}
    probe_ref = "Предварительный расчёт"
    while probe_ref in documents:
        probe_ref += "·"

    def fits(kg):
        request = ExecutionRequest(decision_id=decision.id, lot_id=lot_id, accepted_kg=kg, occurred_at=occurred_at,
                                   published_at=known, known_at=known, source_ref=probe_ref)
        try:
            node, _, debits, _ = verify_operation(inputs, decision, request, registered, shipment)
            event = dict(request.model_dump(mode="json"), scenario_id=decision.scenario_id, node=node,
                         debits_kg=debits, origin_node=next(iter(debits)) if len(debits) == 1 else None)
            verify_stock(visible, related, event)
        except HTTPException as error:
            if error.detail not in ("carrier_acceptance_precedes_shipment", "carrier_stock_insufficient"):
                raise
            return False
        return True

    if upper <= 0 or fits(upper):
        return max(upper, 0)
    low, high = 0, upper - 1
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return low

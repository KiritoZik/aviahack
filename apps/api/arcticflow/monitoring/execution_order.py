"""Allocate each document to cargo that reached its recipient in time."""
from collections import Counter
from datetime import datetime

from fastapi import HTTPException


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
    for row in sorted([*previous, new], key=lambda r: (_time(r, "occurred_at"), _time(r, "known_at"), r["source_ref"])):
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

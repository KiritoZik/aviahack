"""One projection of cargo documents for planning and monitoring."""
from collections import Counter
from datetime import datetime

from contracts.decision import Bundle, LotState, Receipt


def shipments(bundle):
    by_lot = {bundle.shipment.lot: bundle.shipment}
    by_lot.update((d.shipment.lot, d.shipment) for d in bundle.companion_demands)
    if bundle.allocation:
        by_lot.update((d.shipment.lot, d.shipment) for d in bundle.allocation.demands)
    return by_lot


def with_executions(bundle: Bundle, rows: list[dict], cutoff) -> Bundle:
    cargo = shipments(bundle)
    receipts = [r for r in bundle.receipts if r.lot not in cargo or
                (r.point, r.cargo) == (cargo[r.lot].point, cargo[r.lot].cargo)]
    for row in rows:
        shipment = cargo.get(row["lot_id"])
        if not shipment or row.get("scenario_id", "yana-food-v2") != bundle.id or row.get("kind") == "arrival":
            continue
        receipts.append(Receipt(
            node=row.get("node") or shipment.point, point=row.get("point") or shipment.point, lot=shipment.lot,
            cargo=row.get("cargo") or shipment.cargo, act_id=row["source_ref"], kind=row.get("kind", "final"),
            kg=row["accepted_kg"], occurred_at=row["occurred_at"], known_at=row["known_at"],
            origin_node=row.get("origin_node"), debits_kg=row.get("debits_kg", {}),
        ))
    visible = {}
    for act in sorted(receipts, key=lambda a: a.known_at):
        if max(act.known_at, act.occurred_at) <= cutoff:
            visible[(act.lot, act.act_id, act.kind)] = act
    return bundle.model_copy(update={"receipts": list(visible.values())})


def lot_states(bundle, as_of, point=None, cargo=None):
    manifest_visible = bundle.allocation and bundle.allocation.known_at <= as_of
    lots = shipments(bundle).values() if manifest_visible or (bundle.companion_demands and bundle.known_at <= as_of) else [bundle.shipment]
    result = []
    for shipment in lots:
        if point and shipment.point != point:
            continue
        if cargo and cargo != shipment.cargo and not manifest_visible:
            continue
        locations = Counter({shipment.origin: shipment.mass_kg})
        accepted = 0
        docs = {}
        for receipt in sorted(bundle.receipts, key=lambda r: r.known_at):
            if ((receipt.lot, receipt.point, receipt.cargo) == (shipment.lot, shipment.point, shipment.cargo)
                    and max(receipt.known_at, receipt.occurred_at) <= as_of):
                docs[receipt.act_id, receipt.kind] = receipt
        for act in sorted(docs.values(), key=lambda r: r.occurred_at):
            if act.kind == "final" and act.node != shipment.point:
                continue
            # Imported final receipts may omit the upstream node. Draw from the
            # most recent transfer locations first, then the origin stock.
            sources = [act.origin_node] if act.origin_node else [
                *reversed([n for n in locations if n != shipment.origin]), shipment.origin,
            ]
            left = act.kg
            for source in sources:
                amount = min(locations[source], act.debits_kg.get(source, 0) if act.debits_kg else left)
                locations[source] -= amount
                left -= amount
            if left:
                raise ValueError(f"Недостаточно груза в узле для акта {act.act_id}")
            if act.kind == "transfer":
                locations[act.node] += act.kg
            else:
                accepted += act.kg
        result.append(LotState(lot_id=shipment.lot, point=shipment.point, cargo=shipment.cargo,
                               obligation_kg=shipment.mass_kg, accepted_kg=accepted,
                               remaining_kg=max(0, shipment.mass_kg - accepted),
                               locations_kg={k: v for k, v in locations.items() if v > 0}))
    return result


def available_stock(state, cutoff, moves, trips, executions):
    """Deduct each outstanding assignment from its documented position."""
    stock = {row.lot_id: row.locations_kg.copy() for row in lot_states(state, cutoff)}
    paths = {trip.path.id: trip.path for trip in trips}
    for move in moves:
        path = move.trip_configuration.path if move.trip_configuration else paths.get(move.path_id)
        if path is None:
            continue
        nodes = [leg.destination for leg in path.legs[:-1] if leg.destination != leg.origin]
        for assignment in move.assignments:
            locations = stock.get(assignment.lot, {})
            pending = assignment.kg
            for node in reversed(nodes):
                transferred = sum(r.get("path_allocations_kg", {}).get(move.path_id, r["accepted_kg"]) for r in executions if r.get("kind") == "transfer"
                                  and r.get("scenario_id", "yana-food-v2") == state.id
                                  and max(datetime.fromisoformat(r["occurred_at"]), datetime.fromisoformat(r["known_at"])) <= cutoff
                                  and r["lot_id"] == assignment.lot and (r.get("path_id") == move.path_id or move.path_id in r.get("path_allocations_kg", {}))
                                  and r.get("node") == node)
                held = min(transferred, locations.get(node, 0), pending)
                locations[node] = locations.get(node, 0) - held
                pending -= held
            origin = path.legs[0].origin
            locations[origin] = max(0, locations.get(origin, 0) - pending)
    return stock

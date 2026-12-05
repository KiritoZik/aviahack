"""Exact loading-unit enumeration for the two dated river voyages of the exercise."""

from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from itertools import product

from contracts.decision import Resource
from contracts.event_replan import (
    EventAllocationRow,
    EventAssignment,
    EventMove,
    EventPlan,
    EventReplanInput,
    EventReplanResult,
    EventTrip,
    EventTripCheck,
)

from logistics.routing.allocation import _remaining
from logistics.routing.paths import assess, overlaps


@dataclass
class _Candidate:
    trip: EventTrip
    resource: Resource
    check: EventTripCheck
    lot_capacity_kg: list[int]


def _fraction(value: float) -> Fraction:
    return Fraction(str(value))


def _candidate(data: EventReplanInput, trip: EventTrip, resources, requested):
    leg = trip.path.legs[0]
    resource = resources[leg.resources[0]]
    event = max((
        event for event in data.events
        if event.segment == leg.segment and event.known_at <= data.as_of
        and overlaps(leg.start, leg.end, event.validity)
    ), key=lambda e: (e.known_at, e.measured_at, e.event_id), default=None)
    depth = event.depth_cm if event and event.validity.start <= leg.start and leg.end <= event.validity.end else None
    margin_cm = _fraction(leg.margin_m) * 100
    latest = leg.start - timedelta(hours=resource.approach_h + trip.path.mobilize_h)
    path = trip.path.model_copy(update={"legs": [leg.model_copy(update={
        "draft_m": trip.empty_draft_cm / 100,
        "depth_m": depth / 100 if depth is not None else None,
    })]})
    options = [
        assess(path, demand.shipment, resources, data.as_of, kg, {})
        for demand, kg in zip(data.manifest.demands, requested)
        if kg
    ]
    max_kg = 0
    hydro_reasons = []
    if depth is not None:
        rise = _fraction(trip.full_draft_cm) - _fraction(trip.empty_draft_cm)
        allowable = (_fraction(depth) - _fraction(trip.empty_draft_cm) - margin_cm) * resource.capacity_kg / rise
        max_kg = max(0, min(resource.capacity_kg, int(allowable)))
        hydro_reasons.append(
            f"Учебный промер {depth:g} см, запас {float(margin_cm):g} см. "
            f"Предел массы по осадке {max_kg // data.unit_kg * data.unit_kg:g} кг с учётом шага загрузки."
        )
    else:
        hydro_reasons.append("Нет учебного промера, покрывающего весь интервал перехода")
    option_iter = iter(options)
    capacities = []
    for kg in requested:
        option = next(option_iter) if kg else None
        capacities.append(min(max_kg, option.kg) if option and option.status == "feasible" else 0)
    status = (
        "feasible" if any(kg >= data.unit_kg for kg in capacities)
        else "conditional" if any(o.status == "conditional" for o in options) and depth is None
        else "conditional" if max_kg >= data.unit_kg and any(o.status == "conditional" for o in options)
        else "excluded"
    )
    reasons = list(dict.fromkeys([*hydro_reasons, *(reason for option in options for reason in option.reasons)]))
    return _Candidate(trip, resource, EventTripCheck(
        path_id=trip.path.id, label=trip.path.label, status=status, reasons=reasons,
        depth_cm=depth, max_kg=None if status == "conditional"
        else max_kg // data.unit_kg * data.unit_kg if status == "feasible" else 0,
        event_id=event.event_id if event else None, source_ref=trip.source_ref,
        event_source_ref=event.source_ref if event else None, latest_start=latest, acceptance_at=leg.end,
    ), capacities)


def solve_event_replan(data: EventReplanInput) -> EventReplanResult:
    if data.manifest.known_at > data.as_of:
        raise ValueError("Утверждённый манифест ещё не доступен к срезу")

    receipts = sorted((r for r in data.receipts if max(r.occurred_at, r.known_at) <= data.as_of), key=lambda r: r.known_at)
    demands = data.manifest.demands
    requested = [_remaining(d.shipment, receipts) for d in demands]
    resources = {resource.id: resource for resource in data.fleet}
    candidates = [_candidate(data, trip, resources, requested) for trip in data.trips]
    candidates.sort(key=lambda c: (c.trip.reserve, c.trip.path.id))
    approved = candidates[0]
    approved_kg = [min(d.planned_kg, kg) for d, kg in zip(demands, requested)]
    order = sorted(range(len(demands)), key=lambda index: (demands[index].shipment.priority, demands[index].shipment.deadline, demands[index].shipment.id))
    priorities = sorted({d.shipment.priority for d in demands})
    hard_priorities = [priority for priority in priorities if priority <= 2]
    volume_per_kg = [_fraction(d.shipment.volume_m3) / d.shipment.mass_kg for d in demands]
    unit_kg = data.unit_kg
    time_origin = data.as_of

    base = [[0] * len(candidates) for _ in demands]
    free_m3 = _fraction(approved.resource.capacity_m3)
    free_kg = approved.check.max_kg or 0
    for i, qty in enumerate(approved_kg):
        loaded = min(qty, free_kg, approved.lot_capacity_kg[i], free_m3 // volume_per_kg[i]) // unit_kg * unit_kg
        base[i][0] = loaded
        free_m3 -= loaded * volume_per_kg[i]
        free_kg -= loaded
    if sum(loaded[0] for loaded in base) == sum(approved_kg):
        for reserve in candidates[1:]:
            if reserve.check.status == "feasible":
                reserve.check.status = "standby"
                reserve.check.reasons.append("Общий рейс вмещает весь утверждённый манифест")

    def totals(grid):
        delivered = [sum(row) for row in grid]
        loaded = [sum(column) for column in zip(*grid)]
        used = [c for c, mass in zip(candidates, loaded) if mass]
        direct = sum(_fraction(c.trip.path.rate_rub_kg) * mass + c.trip.fixed_cost_rub
                     for c, mass in zip(candidates, loaded) if mass)
        penalty = sum((kg - got) * data.shortfall_rates[d.shipment.priority]
                      for d, kg, got in zip(demands, requested, delivered))
        exposure = sum(c.trip.path.exposure * mass for c, mass in zip(candidates, loaded))
        return delivered, loaded, direct, penalty, exposure, used

    def make_plan(strategy, grid):
        delivered, loaded, direct, penalty, _, used = totals(grid)
        rows = []
        for i in order:
            d, kg, got = demands[i], requested[i], delivered[i]
            reasons = []
            if got < kg:
                if strategy == "baseline" and got <= approved_kg[i]:
                    reasons.append(f"В утверждённом манифесте {approved_kg[i]} кг; доступно к отправке {got} кг")
                elif not got and not used:
                    reasons.extend(c.check.reasons[0] for c in candidates if c.check.reasons)
                else:
                    reasons.append("Остаток сверх доступной массы и объёма с учётом приоритета партий")
                if (kg - got) % unit_kg:
                    reasons.append(f"Часть остатка меньше шага загрузки {unit_kg} кг")
            rows.append(EventAllocationRow(lot=d.shipment.lot, cargo_label=d.cargo_label, priority=d.shipment.priority,
                                           requested_kg=kg, delivered_kg=got, remaining_kg=kg - got, reasons=reasons))
        moves = []
        for j, (candidate, mass) in enumerate(zip(candidates, loaded)):
            if not mass:
                continue
            volume = sum(grid[i][j] * volume_per_kg[i] for i in order)
            empty = _fraction(candidate.trip.empty_draft_cm)
            draft = empty + (_fraction(candidate.trip.full_draft_cm) - empty) * mass / candidate.resource.capacity_kg
            moves.append(EventMove(
                path_id=candidate.trip.path.id, label=candidate.trip.path.label, resource_id=candidate.resource.id,
                kg=mass, volume_m3=float(volume), draft_cm=float(draft),
                latest_start=candidate.check.latest_start, acceptance_at=candidate.check.acceptance_at,
                assignments=[EventAssignment(lot=demands[i].shipment.lot, kg=grid[i][j]) for i in order if grid[i][j]],
            ))
        return EventPlan(
            strategy=strategy, rows=rows, moves=moves, delivered_kg=sum(delivered),
            critical_shortfall_kg=sum(row.remaining_kg for row in rows if row.priority == 1),
            remaining_kg=sum(requested) - sum(delivered), direct_cost_rub=round(direct),
            shortfall_cost_rub=penalty, total_cost_rub=round(direct) + penalty,
            latest_start=min((c.check.latest_start for c in used), default=None),
            acceptance_at=max((c.check.acceptance_at for c in used), default=None),
        )

    winners = {}
    grid = [[0] * len(candidates) for _ in demands]

    def search(depth, free_kgs, free_m3s):
        if depth == len(order):
            delivered, _, direct, penalty, exposure, used = totals(grid)
            coverage = tuple(-sum(delivered[i] for i in order if demands[i].shipment.priority == priority)
                             for priority in priorities)
            hard_floor = coverage[:len(hard_priorities)]
            arrival = max((c.check.acceptance_at for c in used), default=time_origin)
            stable = tuple(tuple(grid[i]) for i in order)
            for name, criteria in (
                ("critical", (coverage, exposure, direct + penalty, arrival)),
                ("direct_cost", (direct, coverage, arrival, exposure)),
                ("total_cost", (direct + penalty, coverage, arrival, exposure)),
            ):
                score = (hard_floor, *criteria, stable)
                if name not in winners or score < winners[name][0]:
                    winners[name] = score, [row[:] for row in grid]
            return

        i = order[depth]
        limits = [min(requested[i], candidate.lot_capacity_kg[i], free_kgs[j], free_m3s[j] // volume_per_kg[i])
                  for j, candidate in enumerate(candidates)]
        for amounts in product(*(range(0, limit + 1, unit_kg) for limit in limits)):
            if sum(amounts) <= requested[i]:
                grid[i] = amounts
                search(depth + 1, [kg - used for kg, used in zip(free_kgs, amounts)],
                       [m3 - used * volume_per_kg[i] for m3, used in zip(free_m3s, amounts)])

    search(0, [(c.check.max_kg or 0) if c.check.status == "feasible" else 0 for c in candidates],
           [_fraction(c.resource.capacity_m3) for c in candidates])
    plans = [make_plan(strategy, winner[1]) for strategy, winner in winners.items()] if any(
        any(row) for row in winners["critical"][1]
    ) else []
    status = (
        "fulfilled" if not sum(requested)
        else ("partial" if plans[0].remaining_kg else "proposal") if plans
        else "conditional" if any(candidate.check.status == "conditional" for candidate in candidates)
        else "closed"
    )
    hard_floor = None
    if status != "conditional":
        hard_floor = {
            priority: sum(row.delivered_kg for row in plans[0].rows if row.priority == priority) if plans else 0
            for priority in hard_priorities
        }
    return EventReplanResult(as_of=data.as_of, revision=data.revision, status=status, hard_floor_kg=hard_floor,
                             baseline=make_plan("baseline", base), plans=plans, trips=[c.check for c in candidates])

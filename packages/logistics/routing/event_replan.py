"""Exact joint packing of the dated candidate paths in a fixed decision input."""

from dataclasses import dataclass
from fractions import Fraction

from contracts.decision import Action, AllocationCase
from contracts.event_replan import (
    EventAllocationRow,
    EventAssignment,
    EventEffect,
    EventMove,
    EventPlan,
    EventReplanInput,
    EventReplanResult,
    EventReservation,
    EventSearchSummary,
    EventTrip,
    EventTripCheck,
    ScenarioCost,
)

from logistics.routing.allocation import _remaining
from logistics.routing.event_constraints import (
    PathLimits,
    assess_path,
    common_path_conflict,
    fraction,
    measure_protected_periods,
    required_depth_cm,
)
from logistics.routing.paths import assess


@dataclass
class _Candidate:
    trip: EventTrip
    physical: PathLimits
    check: EventTripCheck
    lot_capacity_kg: list[int]
    lot_reasons: list[list[str]]


def _candidate(data, trip, physical, resources, requested, total_remaining, protected, *, legacy, legacy_explanations):
    capacities, per_lot, statuses = [], [], []
    for demand, kg, outstanding in zip(data.manifest.demands, requested, total_remaining):
        shipment = demand.shipment
        origin = trip.path.legs[0].origin
        stock = data.stock_kg_by_node.get(shipment.lot)
        on_site = stock.get(origin, 0) if stock is not None else kg
        cap = min(kg, on_site, trip.per_lot_cap_kg.get(shipment.lot, kg))
        reserve = data.reserve_caps_kg.get(shipment.lot, kg)
        if trip.reserve:
            cap = min(cap, reserve)
        elif data.independent_reserve:
            cap = min(cap, max(0, outstanding - reserve))
        restricted = trip.allowed_lots is not None and shipment.lot not in trip.allowed_lots
        if not cap or restricted:
            capacities.append(0)
            per_lot.append(["В этом пункте нет доступного остатка партии"] if not on_site and kg
                           else ["Партия не допущена в этот рейс"] if restricted else [])
            continue
        if stock is not None:
            shipment = shipment.model_copy(update={"origin": origin})
        option = assess(physical.path, shipment, resources, data.as_of, cap, protected)
        environmental = [limit.reason for limit in physical.limits if limit.limit_kind in {"wind", "ice"}]
        status = option.status
        possible_kg = min(option.kg, physical.max_kg)
        minimum_kg = kg if shipment.lot in data.indivisible_lots else data.unit_kg
        if physical.blocked or (not legacy and possible_kg < minimum_kg):
            status = "excluded"
        elif status == "feasible" and physical.conditional:
            status = "conditional"
        cargo_kg = possible_kg if status == "feasible" else 0
        if shipment.lot in data.indivisible_lots and cargo_kg < kg:
            cargo_kg = 0
            per_lot.append(["Деление партии запрещено, целая партия в рейс не помещается", *option.reasons])
        else:
            per_lot.append([*environmental, *option.reasons])
        statuses.append(status)
        capacities.append(cargo_kg)

    status = ("feasible" if any(qty >= data.unit_kg or (
        qty and demand.shipment.lot in data.indivisible_lots
    ) for qty, demand in zip(capacities, data.manifest.demands))
              else "conditional" if "conditional" in statuses else "excluded")
    index = physical.limiting_depth_index
    limiting = physical.limits[index] if index is not None else None
    event = physical.limiting_event
    reference = None
    if not legacy_explanations and limiting and limiting.status != "observed":
        reference, event = event, None
    reasons = list(dict.fromkeys([*(limit.reason for limit in physical.limits), *(r for lot in per_lot for r in lot)]))
    return _Candidate(trip, physical, EventTripCheck(
        path_id=trip.path.id, label=trip.path.label, status=status, reasons=reasons,
        depth_cm=limiting.depth_cm if limiting else None,
        max_kg=None if status == "conditional" else
        physical.max_kg // data.unit_kg * data.unit_kg if status == "feasible" else 0,
        event_id=event.event_id if event else None, source_ref=trip.source_ref,
        event_source_ref=event.source_ref if event else None,
        limiting_depth_index=None if legacy_explanations else index, reference_sounding=reference,
        latest_start=physical.latest_start, acceptance_at=trip.path.legs[-1].end,
        leg_limits=physical.limits,
    ), capacities, per_lot)


def _passage_status(limits, mass, *, legacy_v2):
    if not mass:
        return "feasible"
    if limits.blocked or mass > limits.max_kg:
        return "excluded"
    if legacy_v2:
        return "excluded" if limits.unknown_depth else "feasible"
    return "conditional" if limits.conditional else "feasible"


def _loaded_leg_limits(trip, resources, mass, limits):
    sailing = [leg for leg in trip.path.legs if leg.operation == "sail"]
    if not sailing:
        return None, limits
    drafts = {(leg.segment, leg.start): required_depth_cm(trip, leg, resources, mass) for leg in sailing}
    loaded_limits = []
    for limit in limits:
        if limit.limit_kind != "depth":
            loaded_limits.append(limit)
            continue
        required = drafts[(limit.segment, limit.leg_start or limit.start)]
        loaded_limits.append(limit.model_copy(update={
            "required_depth_cm": float(required),
            "spare_cm": float(fraction(limit.depth_cm) - required) if limit.depth_cm is not None else None,
        }))
    draft = max(drafts[(leg.segment, leg.start)] - fraction(leg.margin_m) * 100 for leg in sailing)
    return float(draft), loaded_limits


def _stock_origin(data, candidate, i):
    lot = data.manifest.demands[i].shipment.lot
    origin = candidate.trip.path.legs[0].origin
    return (lot, origin) if lot in data.stock_kg_by_node else None


def _amounts(limit, demand, requested, unit, indivisible):
    if demand.shipment.lot in indivisible:
        return (0, requested) if 0 < requested <= limit else (0,)
    return range(0, limit + 1, unit)


def _remaining_reasons(data, candidates, tally, i, grid, conflicts, density, direct_plan, *, legacy_v2):
    demand = data.manifest.demands[i]
    lot = demand.shipment.lot
    row = grid[i]
    left = tally.requested[i] - tally.delivered[i]
    if left == 0:
        return []
    if lot in data.indivisible_lots:
        return ["Деление партии запрещено. Нужен один рейс для всего доступного остатка."]
    reasons = []
    if direct_plan == "baseline":
        reasons.append(f"В утверждённом манифесте {demand.planned_kg} кг; к сроку {tally.delivered[i]} кг")
    if any(assignment.lot == lot and move.acceptance_at < data.as_of
           for move in data.locked_moves for assignment in move.assignments):
        reasons.append("Срок закреплённого рейса прошёл. Нужен акт или подтверждение нового срока.")
    if not legacy_v2 and lot in data.stock_kg_by_node:
        stock_at_node = data.stock_kg_by_node[lot]
        used_at_node = {}
        for candidate, mass in zip(candidates, row):
            node = candidate.trip.path.legs[0].origin
            used_at_node[node] = used_at_node.get(node, 0) + mass
        for node, used in used_at_node.items():
            if used and stock_at_node[node] - used < data.unit_kg:
                reasons.append(f"{node} · свободный запас партии меньше шага загрузки")
    for j, candidate in enumerate(candidates):
        if candidate.check.status != "feasible":
            rejected = candidate.lot_reasons[i] or candidate.check.reasons[:1]
            reasons.extend(f"{candidate.trip.path.label} · {reason}" for reason in rejected)
            continue
        if not candidate.lot_capacity_kg[i]:
            reasons.extend(f"{candidate.trip.path.label} · {reason}" for reason in candidate.lot_reasons[i])
            continue
        loaded_kg = tally.loaded[j]
        loaded_volume = sum(other[j] * m3_per_kg for other, m3_per_kg in zip(grid, density))
        if not loaded_kg and any(tally.loaded[k] for k in conflicts[j]):
            reasons.append(f"{candidate.trip.path.label} · ресурс занят другим рейсом выбранного плана")
        elif candidate.physical.max_m3 - loaded_volume < data.unit_kg * density[i]:
            reasons.append(f"{candidate.trip.path.label} · свободного объёма трюма меньше шага загрузки")
        elif candidate.physical.max_kg - loaded_kg < data.unit_kg:
            limiting = min(
                (limit for limit in candidate.check.leg_limits if limit.max_kg is not None),
                key=lambda limit: limit.max_kg, default=None,
            )
            if limiting and limiting.max_kg == candidate.physical.max_kg:
                reasons.append(f"{limiting.segment} · {limiting.reason}")
            else:
                reasons.append(f"{candidate.trip.path.label} · достигнут предел массы ресурса")
        elif candidate.lot_capacity_kg[i] - row[j] < data.unit_kg:
            reasons.append(f"{candidate.trip.path.label} · исчерпан допуск партии к рейсу")
    if left % data.unit_kg:
        reasons.append(f"Часть остатка меньше шага загрузки {data.unit_kg} кг")
    return list(dict.fromkeys(reasons)) or ["Дополнительная загрузка меняет приоритет или цену выбранной политики"]


@dataclass(frozen=True)
class _Tally:
    requested: list[int]
    delivered: list[int]
    loaded: list[int]
    direct: Fraction
    penalty: Fraction
    exposure: int
    scenario_costs: list[ScenarioCost]


def solve_event_replan(
    data: EventReplanInput, *, legacy_v2: bool = False, legacy_full_leg_depth: bool = False,
    legacy_explanations: bool = False,
) -> EventReplanResult:
    legacy = legacy_v2 or legacy_full_leg_depth
    legacy_explanations = legacy_explanations or legacy
    if data.manifest.known_at > data.as_of:
        raise ValueError("Утверждённый манифест ещё не доступен к срезу")
    receipts = sorted(
        (r for r in data.receipts if max(r.occurred_at, r.known_at) <= data.as_of),
        key=lambda r: (r.known_at, r.occurred_at),
    )
    demands = data.manifest.demands
    requested = [_remaining(d.shipment, receipts) for d in demands]
    retained_at_lot = {
        d.shipment.lot: sum(
            assignment.kg for move in data.locked_moves for assignment in move.assignments
            if assignment.lot == d.shipment.lot
        )
        for d in demands
    }
    def retained_delivery(moves):
        accepted = [0] * len(demands)
        for move in moves:
            for i, demand in enumerate(demands):
                shipment = demand.shipment
                if data.as_of <= move.acceptance_at <= shipment.deadline:
                    accepted[i] += sum(a.kg for a in move.assignments if a.lot == shipment.lot)
        return [min(got, kg) for got, kg in zip(accepted, requested)]

    open_kg = [
        max(0, kg - retained_at_lot[d.shipment.lot])
        for d, kg in zip(demands, requested)
    ]
    resources = {resource.id: resource for resource in data.fleet}
    protected = measure_protected_periods(data)
    scenarios = [item for item in data.scenarios if item.known_at <= data.as_of]
    operational = next((item for item in scenarios if item.use_for_dispatch), None)
    trips = sorted(data.trips, key=lambda t: (t.reserve, t.path.id))

    def path_limits(trip, scenario, *, remaining_only=False):
        return assess_path(data, trip, resources, scenario, remaining_only=remaining_only,
                           legacy_full_leg_depth=legacy, legacy_explanations=legacy_explanations)

    candidates = [
        _candidate(data, trip, path_limits(trip, operational), resources, open_kg, requested, protected,
                   legacy=legacy, legacy_explanations=legacy_explanations)
        for trip in trips
    ]
    scenario_limits = [[path_limits(trip, scenario) for trip in trips] for scenario in scenarios]
    trips_by_id = {trip.path.id: trip for trip in trips}

    def assess_retained(move, scenario, *, explain=False):
        trip = move.trip_configuration or trips_by_id.get(move.path_id)
        if trip is None or any(rid not in resources for leg in trip.path.legs for rid in leg.resources):
            return ("feasible" if legacy_v2 else "conditional"), move
        limits = path_limits(trip, scenario, remaining_only=True)
        # Reconciliation changes outstanding obligations, while the booked
        # physical load still determines the draft until dispatch is amended.
        loaded_kg = move.kg if legacy_v2 else move.booked_kg or move.kg
        status = _passage_status(limits, loaded_kg, legacy_v2=legacy_v2)
        if explain:
            draft, loaded_limits = _loaded_leg_limits(trip, resources, loaded_kg, limits.limits)
            move = move.model_copy(update={"draft_cm": draft, "leg_limits": loaded_limits})
        return status, move

    retained = data.locked_moves
    deliverable_retained = retained
    conditional_retained = []
    if not legacy:
        assessments = [assess_retained(move, operational, explain=True) for move in retained]
        retained = [move for _, move in assessments]
        deliverable_retained = [move for status, move in assessments if status == "feasible"]
        conditional_retained = [move for status, move in assessments if status == "conditional"]
    retained_by_deadline = retained_delivery(deliverable_retained)

    retained_by_scenario = []
    for scenario in scenarios:
        statuses = [assess_retained(move, scenario) for move in data.locked_moves]
        retained_by_scenario.append((
            retained_delivery(move for status, move in statuses if status == "feasible"),
            retained_delivery(move for status, move in statuses if status == "conditional"),
        ))
    conflicts = [
        {k for k, other in enumerate(candidates) if k != j and common_path_conflict(candidate.physical, other.physical)}
        for j, candidate in enumerate(candidates)
    ]
    priorities = sorted({d.shipment.priority for d in demands})
    hard_priorities = [priority for priority in priorities if priority in data.protected_priorities]
    order = sorted(range(len(demands)), key=lambda i: (
        demands[i].shipment.priority, demands[i].shipment.deadline, demands[i].shipment.id,
    ))
    density = [fraction(d.shipment.volume_m3) / d.shipment.mass_kg for d in demands]

    base = [[0] * len(trips) for _ in demands]
    physical_kg = [c.physical.max_kg if c.check.status == "feasible" else 0 for c in candidates]
    physical_m3 = [c.physical.max_m3 for c in candidates]
    free_kg, free_m3 = physical_kg[:], physical_m3[:]
    approved_ids = (
        {d.shipment.lot: d.shipment.baseline.id for d in demands}
        if isinstance(data.manifest, AllocationCase) else data.manifest.approved_paths
    )
    indexes = {trip.path.id: j for j, trip in enumerate(trips)}
    base_load = [0] * len(trips)
    approved_kg = [min(d.planned_kg, kg) for d, kg in zip(demands, open_kg)]
    for i, qty in enumerate(approved_kg):
        demand = demands[i]
        j = indexes[approved_ids[demand.shipment.lot]]
        if any(base_load[k] for k in conflicts[j]):
            continue
        limit = min(qty, free_kg[j], candidates[j].lot_capacity_kg[i], free_m3[j] // density[i])
        loaded = _amounts(limit, demand, open_kg[i], data.unit_kg, data.indivisible_lots)[-1]
        base[i][j] = loaded
        base_load[j] += loaded
        free_kg[j] -= loaded
        free_m3[j] -= loaded * density[i]
    if data.reserve_rule == "approved_manifest_shortfall" and sum(base_load) == sum(approved_kg):
        for j, candidate in enumerate(candidates):
            if candidate.trip.reserve and candidate.check.status == "feasible":
                candidate.check.status = "standby"
                candidate.check.reasons.append("Общие рейсы вмещают утверждённые назначения")
                physical_kg[j] = 0

    rates = [data.shortfall_rates[d.shipment.priority] for d in demands]
    weight = sum(scenario.weight for scenario in scenarios)

    def evaluate(grid, explain=False):
        delivered = [retained + sum(row) for retained, row in zip(retained_by_deadline, grid)]
        loaded = [sum(column) for column in zip(*grid)]
        direct = sum(fraction(trip.path.rate_rub_kg) * mass + trip.fixed_cost_rub
                     for trip, mass in zip(trips, loaded) if mass)
        nominal_penalty = sum((kg - got) * rate for kg, got, rate in zip(requested, delivered, rates))
        exposure = sum(trip.path.exposure * mass for trip, mass in zip(trips, loaded))
        weighted = 0
        costs = []
        for scenario, limits, (retained_delivery_kg, retained_conditional_kg) in zip(scenarios, scenario_limits, retained_by_scenario):
            statuses = [_passage_status(trial, mass, legacy_v2=legacy_v2) for trial, mass in zip(limits, loaded)]
            # Evaluate the booked loads without reallocating their cargo.
            by_lot = [retained + sum(x for x, status in zip(row, statuses) if status == "feasible")
                      for retained, row in zip(retained_delivery_kg, grid)]
            penalty = sum((kg - got) * rate for kg, got, rate in zip(requested, by_lot, rates))
            weighted += penalty * scenario.weight
            if explain:
                costs.append(ScenarioCost(
                    scenario_id=scenario.scenario_id, weather_release_id=scenario.weather_release_id,
                    weight=scenario.weight, calibration_status=scenario.calibration_status,
                    delivered_kg=sum(by_lot), shortfall_cost_rub=penalty,
                    unconfirmed_kg=sum(retained_conditional_kg) + sum(
                        mass for mass, status in zip(loaded, statuses) if status == "conditional"
                    ),
                ))
        penalty = Fraction(weighted, weight) if weight else Fraction(nominal_penalty)
        return _Tally(requested, delivered, loaded, direct, penalty, exposure, costs)

    def make_plan(strategy, grid):
        tally = evaluate(grid, explain=True)
        rows = [
            EventAllocationRow(
                lot=demands[i].shipment.lot, cargo_label=demands[i].cargo_label,
                priority=demands[i].shipment.priority, requested_kg=requested[i],
                delivered_kg=tally.delivered[i], remaining_kg=requested[i] - tally.delivered[i],
                reasons=_remaining_reasons(data, candidates, tally, i, grid, conflicts, density, strategy, legacy_v2=legacy_v2),
            )
            for i in order
        ]
        moves = []
        for j, (candidate, mass) in enumerate(zip(candidates, tally.loaded)):
            if not mass:
                continue
            trip = candidate.trip
            movement = next(leg for leg in trip.path.legs if leg.operation in {"sail", "transport"})
            draft, move_limits = _loaded_leg_limits(trip, resources, mass, candidate.check.leg_limits)
            moves.append(EventMove(
                path_id=trip.path.id, label=trip.path.label, resource_id=movement.resources[0],
                kg=mass, volume_m3=float(sum(grid[i][j] * density[i] for i in order)),
                draft_cm=draft,
                latest_start=candidate.check.latest_start, acceptance_at=candidate.check.acceptance_at,
                assignments=[EventAssignment(lot=demands[i].shipment.lot, kg=grid[i][j]) for i in order if grid[i][j]],
                actions=[Action.model_validate(leg.model_dump(include=set(Action.model_fields))) for leg in trip.path.legs],
                reservations=[
                    EventReservation(resource_id=resource_id, start=use.start, end=use.end)
                    for resource_id, use in candidate.physical.uses.items()
                ],
                leg_limits=move_limits, trip_configuration=trip,
            ))
        return EventPlan(
            strategy=strategy, rows=rows, moves=moves, delivered_kg=sum(tally.delivered),
            critical_shortfall_kg=sum(row.remaining_kg for row in rows if row.priority == 1),
            remaining_kg=sum(requested) - sum(tally.delivered), direct_cost_rub=round(tally.direct),
            shortfall_cost_rub=round(tally.penalty), total_cost_rub=round(tally.direct) + round(tally.penalty),
            latest_start=min((move.latest_start for move in moves), default=None),
            acceptance_at=max(
                (move.acceptance_at for move in [*moves, *deliverable_retained]),
                default=None,
            ),
            retained_moves=retained,
            scenario_costs=tally.scenario_costs,
        )

    strategies = ("critical", "direct_cost", "total_cost")
    winners = {}
    by_volume = {}
    grid = [[0] * len(trips) for _ in demands]
    used_by_path = [0] * len(trips)
    enumerated = 0
    visited = 0

    def rank():
        nonlocal enumerated
        enumerated += 1
        tally = evaluate(grid)
        coverage = tuple(-sum(tally.delivered[i] for i in order if demands[i].shipment.priority == priority)
                         for priority in priorities)
        floor = tuple(coverage[priorities.index(priority)] for priority in hard_priorities)
        arrival = max((candidate.check.acceptance_at for candidate, mass in zip(candidates, tally.loaded) if mass),
                      default=data.as_of)
        volume = sum(tally.delivered)
        stable = tuple(tuple(grid[i]) for i in order)
        direct_cost = tally.direct
        total_cost = direct_cost + tally.penalty
        scores = (
            (floor, coverage, tally.exposure, total_cost, arrival, stable),
            (floor, direct_cost, coverage, arrival, tally.exposure, stable),
            (floor, total_cost, coverage, arrival, tally.exposure, stable),
        )
        comparable = by_volume.setdefault(volume, {})
        for strategy, score in zip(strategies, scores):
            for target in (winners, comparable):
                if strategy not in target or score < target[strategy][0]:
                    target[strategy] = score, stable

    def search(row_index, col, left, reserve_left, approved_left, free_kg, free_m3, stock):
        nonlocal visited
        visited += 1
        if visited > 1_000_000:
            raise ValueError("Точный перебор превысил 1 000 000 состояний с учётом отсечения")
        if row_index == len(order):
            rank()
            return
        i = order[row_index]
        if col == len(candidates):
            following = order[row_index + 1] if row_index + 1 < len(order) else i
            limits = stock_limits(following)
            search(row_index + 1, 0, open_kg[following], *limits, free_kg, free_m3, stock)
            return
        candidate = candidates[col]
        stock_key = _stock_origin(data, candidate, i)
        stock_at_origin = stock.get(stock_key, 0) if stock_key else left
        simultaneous = any(used_by_path[k] for k in conflicts[col])
        limit = min(
            left, candidate.lot_capacity_kg[i], free_kg[col], free_m3[col] // density[i], stock_at_origin,
            reserve_left if candidate.trip.reserve else approved_left,
        ) if not simultaneous else 0
        for amount in _amounts(limit, demands[i], open_kg[i], data.unit_kg, data.indivisible_lots):
            grid[i][col] = amount
            used_by_path[col] += amount
            free_kg[col] -= amount
            free_m3[col] -= amount * density[i]
            if stock_key and amount:
                stock[stock_key] -= amount
            search(
                row_index, col + 1, left - amount,
                reserve_left - amount if candidate.trip.reserve else reserve_left,
                approved_left if candidate.trip.reserve else approved_left - amount,
                free_kg, free_m3, stock,
            )
            if stock_key and amount:
                stock[stock_key] += amount
            used_by_path[col] -= amount
            free_kg[col] += amount
            free_m3[col] += amount * density[i]
            grid[i][col] = 0

    def stock_limits(i):
        reserve = data.reserve_caps_kg.get(demands[i].shipment.lot, open_kg[i])
        approved = max(0, requested[i] - reserve) if data.independent_reserve else open_kg[i]
        return reserve, approved

    first = order[0]
    stock = {(lot, node): kg for lot, locations in data.stock_kg_by_node.items() for node, kg in locations.items()}
    search(0, 0, open_kg[first], *stock_limits(first), physical_kg[:], physical_m3[:], stock)

    def plans_for(best):
        plans = []
        for strategy, (_, loads) in best.items():
            unordered = [None] * len(demands)
            for i, row in zip(order, loads):
                unordered[i] = row
            plans.append(make_plan(strategy, unordered))
        return plans

    plans = plans_for(winners)
    volume = plans[0].delivered_kg
    if not volume:
        plans = []
    status = (
        "fulfilled" if not sum(requested)
        else ("partial" if plans[0].remaining_kg else "proposal") if plans
        else "conditional" if any(c.check.status == "conditional" for c in candidates) or any(retained_delivery(conditional_retained))
        else "closed"
    )
    hard_floor = None if status == "conditional" else {
        priority: sum(row.delivered_kg for row in plans[0].rows if row.priority == priority) if plans else 0
        for priority in hard_priorities
    }
    baseline = make_plan("baseline", base)
    return EventReplanResult(
        as_of=data.as_of, revision=data.revision, status=status, hard_floor_kg=hard_floor,
        baseline=baseline, plans=plans, trips=[c.check for c in candidates],
        same_volume_plans=plans_for(by_volume[volume]) if volume else [],
        comparison_volume_kg=volume if volume else None,
        effects=[
            EventEffect(strategy=plan.strategy, modeled_effect_rub=baseline.total_cost_rub - plan.total_cost_rub)
            for plan in plans
        ],
        search=EventSearchSummary(
            enumerated=enumerated, loading_unit_kg=data.unit_kg,
            candidate_paths=[trip.path.id for trip in trips],
        ),
    )

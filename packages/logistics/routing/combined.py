"""Assign divisible cargo to a small set of independently scheduled trips.

The exact search examines up to 2**n - 1 groups of n feasible candidates, with
resource checks and sorting within each group. Use bounded candidate schedules
for a pilot. Larger fleets need pruning or a scheduling optimizer.
"""

from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from itertools import combinations, pairwise

from contracts.contingency import ContingencyLoad, ContingencyMove, ContingencyPlan
from contracts.decision import Option, Path, Resource, Shipment

from logistics.routing.paths import ResourceUse


@dataclass(frozen=True)
class Trip:
    path: Path
    option: Option
    uses: dict[str, ResourceUse]
    fixed_cost_rub: int

    @property
    def rate(self) -> Decimal:
        return Decimal(str(self.path.rate_rub_kg))


def can_schedule(
    routes: list[dict[str, ResourceUse]], resources: dict[str, Resource],
) -> bool:
    scheduled = defaultdict(list)
    for route in routes:
        for rid, use in route.items():
            scheduled[rid].append(use)
    for rid, calls in scheduled.items():
        resource = resources[rid]
        for previous, following in pairwise(sorted(calls, key=lambda call: call.start)):
            if previous.end > following.start:
                return False
            if previous.destination != following.origin and not (
                resource.approach_h > 0
                and previous.destination == resource.node
                and following.origin == resource.approach_to
            ):
                return False
    return True


def feasible_combinations(
    trips: list[Trip], retained: dict[str, ResourceUse], resources: dict[str, Resource],
) -> list[tuple[Trip, ...]]:
    return [
        choices
        for size in range(1, len(trips) + 1)
        for choices in combinations(trips, size)
        if can_schedule([retained, *(trip.uses for trip in choices)], resources)
    ]


@dataclass(frozen=True)
class LotCosts:
    shipment: Shipment
    baseline: Option
    timely_received_kg: int
    remaining_kg: int
    shortfall_rub_kg: int

    @property
    def shortfall_without_reserve(self) -> int:
        return max(0, self.shipment.mass_kg - self.timely_received_kg - self.baseline.kg)

    def price(self, group: tuple[Trip, ...], qty: int, prioritize_exposure=False):
        # A selected trip carries at least one kilogram. Other groups cover
        # dropping a trip completely and avoiding its fixed cost.
        left = qty - len(group)
        moves = []
        exact_transport = Decimal(self.baseline.cost_rub)
        exposure = self.baseline.exposure * self.baseline.kg
        m3_per_kg = Decimal(str(self.shipment.volume_m3)) / self.shipment.mass_kg
        for trip in sorted(group, key=lambda t: (
            t.path.exposure if prioritize_exposure else 0, t.rate, t.option.acceptance_at, t.path.id,
        )):
            kg = 1 + min(left, trip.option.kg - 1)
            cost = trip.fixed_cost_rub + kg * trip.rate
            moves.append(ContingencyMove(
                path_id=trip.path.id, kg=kg, volume_m3=float(kg * m3_per_kg),
                cost_rub=round(exact_transport + cost) - round(exact_transport),
            ))
            exact_transport += cost
            exposure += kg * trip.path.exposure
            left -= kg - 1
        arrivals = [t.option.acceptance_at for t in group]
        if self.baseline.kg:
            arrivals.append(self.baseline.acceptance_at)
        shortfall = max(0, self.shortfall_without_reserve - qty)
        shortfall_cost = shortfall * self.shortfall_rub_kg
        transport = round(exact_transport)
        load = ContingencyLoad(
            moves=sorted(moves, key=lambda move: move.path_id),
            deadline_kg=self.timely_received_kg + self.baseline.kg + qty,
            remaining_kg=self.remaining_kg - self.baseline.kg - qty,
            shortfall_kg=shortfall,
            transport_cost_rub=transport,
            shortfall_cost_rub=shortfall_cost,
            total_cost_rub=transport + shortfall_cost,
            exposure_kg_points=exposure,
            latest_start=min((t.option.latest_start for t in group), default=None),
            acceptance_at=max(arrivals, default=None),
        )
        return load, exact_transport


def choose_plans(
    combinations: list[tuple[Trip, ...]], requested_kg: int, costs: LotCosts,
) -> list[ContingencyPlan]:
    groups = [(group, sum(t.option.kg for t in group)) for group in combinations if len(group) <= requested_kg]
    maximum_kg = min(requested_kg, max((capacity for _, capacity in groups), default=0))
    winners = []
    for strategy in ("deliverability", "cost", "time"):
        plans = []
        for group, capacity in groups:
            if capacity < maximum_kg:
                continue
            load, transport = costs.price(group, maximum_kg, prioritize_exposure=strategy == "deliverability")
            score = {
                "deliverability": (load.exposure_kg_points, transport, load.acceptance_at),
                "cost": (transport, load.exposure_kg_points, load.acceptance_at),
                "time": (load.acceptance_at, transport, load.exposure_kg_points),
            }[strategy]
            plans.append((score, tuple(m.path_id for m in load.moves), load))
        if plans:
            best = min(plans, key=lambda record: record[:2])[2]
            winners.append(ContingencyPlan(strategy=strategy, **best.model_dump()))
    return winners


def choose_economic(
    combinations: list[tuple[Trip, ...]], requested_kg: int, costs: LotCosts,
) -> ContingencyLoad:
    # Each group's first kilogram activates its fixed charge. After that, the
    # minimum is at the point where no further kilogram offsets its penalty.
    no_reserve, transport = costs.price((), 0)
    economic = [(transport + no_reserve.shortfall_cost_rub, -no_reserve.deadline_kg, (), no_reserve)]
    for group in combinations:
        if len(group) > requested_kg:
            continue
        worthwhile_kg = len(group) + sum(
            t.option.kg - 1 for t in group if t.rate <= costs.shortfall_rub_kg
        )
        pickup = max(len(group), min(worthwhile_kg, requested_kg, costs.shortfall_without_reserve))
        load, transport = costs.price(group, pickup)
        economic.append((transport + load.shortfall_cost_rub, -load.deadline_kg,
                         tuple(m.path_id for m in load.moves), load))
    return min(economic, key=lambda record: record[:3])[3]

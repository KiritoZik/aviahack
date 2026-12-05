"""Assess combined reserves without changing the existing single-trip comparison."""

from dataclasses import replace
from datetime import datetime

from contracts.contingency import (
    Contingency,
    ContingencyCandidate,
    ContingencyCase,
    EconomicScenario,
    EmergencyTrip,
)
from contracts.decision import Evidence, Path, Period, Resource, Shipment
from forecast.evidence import known_reports
from forecast.river import PassageForecast

from logistics.routing.combined import (
    LotCosts,
    Trip,
    can_schedule,
    choose_economic,
    choose_plans,
    feasible_combinations,
)
from logistics.routing.paths import assess, resource_uses


def plan_contingency(
    shipment: Shipment,
    case: ContingencyCase | None,
    fleet: list[Resource],
    evidence: list[Evidence],
    as_of: datetime,
    accepted: int,
    forecasts: dict[str, PassageForecast] | None = None,
    timely_accepted: int | None = None,
) -> Contingency | None:
    if case is None or case.known_at > as_of:
        return None

    resources = {resource.id: resource for resource in fleet}
    reports = known_reports(evidence, as_of)
    timely_received = accepted if timely_accepted is None else timely_accepted
    remaining = max(0, shipment.mass_kg - accepted)
    reserve = min(remaining, shipment.reserve_kg)
    base = assess(shipment.baseline, shipment, resources, as_of, remaining - reserve, {}, forecasts, reports)
    baseline_unknown = base.status == "conditional" and remaining > reserve
    coverage = None if baseline_unknown else timely_received + base.kg
    baseline_uses = resource_uses(shipment.baseline, resources) if base.kg else {}
    protected = {rid: [Period(start=use.start, end=use.end)] for rid, use in baseline_uses.items()}
    requested = remaining - base.kg if shipment.reroute_unshipped else reserve
    emergency = {trip.path_id: trip for trip in case.emergency if trip.known_at <= as_of}
    candidates = []
    trips = []

    def inspect(path: Path, metadata: EmergencyTrip | None = None, standby: bool = False) -> None:
        option = assess(path, shipment, resources, as_of, requested, protected, forecasts, reports)
        uses = resource_uses(path, resources)
        status = option.status
        reasons = list(option.reasons)
        if status != "excluded" and not can_schedule([baseline_uses, uses], resources):
            status = "excluded"
            reasons.append("Общий ресурс не успевает к месту рейса с сохранением исходного назначения")
        elif status == "feasible" and standby:
            status = "standby"
            reasons.append("Обычные рейсы закрывают весь объём для корректировки")
        fixed_cost = metadata.fixed_cost_rub if metadata else 0
        if status == "feasible" and option.kg:
            trips.append(Trip(path, option, uses, fixed_cost))
        candidates.append(ContingencyCandidate(
            path_id=path.id,
            label=path.label,
            modes=list(dict.fromkeys(leg.mode for leg in path.legs)),
            resources=list(dict.fromkeys(rid for leg in path.legs for rid in leg.resources)),
            status=status,
            capacity_kg=0 if status == "excluded" else option.kg,
            acceptance_at=option.acceptance_at,
            latest_start=option.latest_start,
            known_at=metadata.known_at if metadata else case.known_at,
            source_ref=metadata.source_ref if metadata else case.source_ref,
            assumptions=metadata.assumptions if metadata else None,
            reasons=reasons,
            fixed_cost_rub=fixed_cost,
            rate_rub_kg=path.rate_rub_kg,
            exposure_points=path.exposure,
        ))

    plans = []
    groups = []
    economic = None
    economic_scenarios = []
    if requested:
        for path in shipment.alternatives:
            inspect(path)
        groups = feasible_combinations(trips, baseline_uses, resources)
        standby = any(len(group) <= requested <= sum(t.option.kg for t in group) for group in groups)
        for path in shipment.contingency_paths:
            if path.id in emergency:
                inspect(path, emergency[path.id], standby=standby)
        if not standby:
            groups = feasible_combinations(trips, baseline_uses, resources)
    if not baseline_unknown:
        costs = LotCosts(shipment, base, timely_received, remaining, case.shortfall_rub_kg)
        plans = choose_plans(groups, requested, costs)
        economic = choose_economic(groups, requested, costs)
        if plans:
            economic_scenarios = [
                EconomicScenario(
                    shortfall_rub_kg=rate,
                    load=economic if rate == case.shortfall_rub_kg else choose_economic(
                        groups, requested, replace(costs, shortfall_rub_kg=rate),
                    ),
                )
                for rate in sorted(set(case.shortfall_scenarios_rub_kg))
            ]

    status = (
        "fulfilled" if coverage is not None and coverage >= shipment.mass_kg
        else "proposal" if plans
        else "conditional" if baseline_unknown or any(c.status == "conditional" for c in candidates)
        else "no_solution"
    )
    return Contingency(
        known_at=case.known_at,
        source_ref=case.source_ref,
        exposure_basis=case.exposure_basis,
        deadline=shipment.deadline,
        baseline_kg=coverage,
        baseline_cost_rub=None if baseline_unknown else base.cost_rub,
        shortfall_rub_kg=case.shortfall_rub_kg,
        shortfall_without_reserve_rub=None if coverage is None
            else max(0, shipment.mass_kg - coverage) * case.shortfall_rub_kg,
        status=status,
        candidates=candidates,
        plans=plans,
        economic=economic,
        economic_scenarios=economic_scenarios,
    )

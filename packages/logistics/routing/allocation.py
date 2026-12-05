"""Compare a shared voyage's approved manifest and its priority-based load."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from fractions import Fraction

from contracts.decision import (
    Allocation,
    AllocationCase,
    AllocationLoad,
    AllocationRow,
    Evidence,
    Period,
    Receipt,
    Resource,
    Shipment,
)
from forecast.evidence import known_reports
from forecast.river import PassageForecast
from logistics.routing.paths import assess


@dataclass
class _Hold:
    free_kg: int
    free_m3: Fraction

    def load(self, kg: int, m3_per_kg: Fraction) -> tuple[int, list[str]]:
        volume_limit_kg = self.free_m3 // m3_per_kg
        loaded_kg = min(kg, self.free_kg, volume_limit_kg)
        reasons = []
        if kg > self.free_kg:
            reasons.append("Общий рейс ограничен свободной грузоподъёмностью")
        if kg > volume_limit_kg:
            reasons.append("Общий рейс ограничен свободным объёмом трюма")
        self.free_kg -= loaded_kg
        self.free_m3 -= loaded_kg * m3_per_kg
        return loaded_kg, reasons


def _remaining(shipment: Shipment, receipts: list[Receipt]) -> int:
    final_by_act = {
        r.act_id: r
        for r in receipts
        if r.kind == "final"
        and (r.lot, r.point, r.cargo) == (shipment.lot, shipment.point, shipment.cargo)
    }
    accepted_kg = sum(r.kg for r in final_by_act.values() if r.node == shipment.point)
    return max(0, shipment.mass_kg - accepted_kg)


def allocate(
    case: AllocationCase,
    fleet: list[Resource],
    as_of: datetime,
    forecasts: dict[str, PassageForecast] | None = None,
    reports: list[Evidence] | None = None,
    receipts: list[Receipt] | None = None,
) -> Allocation | None:
    if case.known_at > as_of:
        return None

    resources = {resource.id: resource for resource in fleet}
    resource = resources.get(case.resource_id)
    if resource is None:
        raise ValueError("Общий ресурс рейса отсутствует в версии флота")

    legs = case.demands[0].shipment.baseline.legs
    if any(leg.resources != [resource.id] or leg.operation != "sail" for leg in legs) or any(
        demand.shipment.baseline.legs != legs for demand in case.demands
    ):
        raise ValueError("Для совместной загрузки требуется общий рейс одного ресурса")

    published = known_reports(reports or [], as_of)
    known_receipts = sorted(
        (r for r in receipts or [] if max(r.occurred_at, r.known_at) <= as_of),
        key=lambda r: r.known_at,
    )
    protected = {resource.id: resource.bookings}
    capacity_m3 = Fraction(str(resource.capacity_m3))
    baseline = _Hold(resource.capacity_kg, capacity_m3)
    adjusted = _Hold(resource.capacity_kg, capacity_m3)
    rows = {}
    assessed = {}

    # Keep approved allocations in manifest order without reallocating unused space.
    for demand in case.demands:
        s = demand.shipment
        requested_kg = _remaining(s, known_receipts)
        m3_per_kg = Fraction(str(s.volume_m3)) / s.mass_kg
        option = assess(
            s.baseline, s, resources, as_of, requested_kg, protected, forecasts, published,
        )
        feasible_kg = option.kg if option.status == "feasible" else 0
        baseline_kg, _ = baseline.load(min(demand.planned_kg, feasible_kg), m3_per_kg)
        assessed[s.id] = (feasible_kg, m3_per_kg)
        rows[s.id] = AllocationRow(
            shipment_id=s.id,
            lot=s.lot,
            cargo=s.cargo,
            cargo_label=demand.cargo_label,
            priority=s.priority,
            requested_kg=requested_kg,
            baseline_kg=baseline_kg,
            adjusted_kg=0,
            remaining_kg=requested_kg,
            reasons=option.reasons if requested_kg else ["Партия уже принята в пункте назначения"],
        )

    ordered = sorted(
        case.demands,
        key=lambda demand: (demand.shipment.priority, demand.shipment.deadline, demand.shipment.id),
    )
    for demand in ordered:
        row = rows[demand.shipment.id]
        feasible_kg, m3_per_kg = assessed[row.shipment_id]
        row.adjusted_kg, hold_reasons = adjusted.load(feasible_kg, m3_per_kg)
        row.remaining_kg -= row.adjusted_kg
        if row.remaining_kg:
            row.reasons.extend(hold_reasons)
            if feasible_kg and resource.capacity_kg < row.requested_kg:
                row.reasons.append("Масса партии превышает грузоподъёмность судна")

    ordered_rows = [rows[demand.shipment.id] for demand in ordered]
    return Allocation(
        resource_id=resource.id,
        capacity_kg=resource.capacity_kg,
        capacity_m3=resource.capacity_m3,
        period=Period(
            start=legs[0].start - timedelta(hours=resource.approach_h),
            end=legs[-1].end,
        ),
        source_ref=case.source_ref,
        protected_bookings=resource.bookings,
        baseline=AllocationLoad(
            loaded_kg=resource.capacity_kg - baseline.free_kg,
            loaded_m3=float(capacity_m3 - baseline.free_m3),
            remaining_kg=sum(row.requested_kg - row.baseline_kg for row in ordered_rows),
        ),
        adjusted=AllocationLoad(
            loaded_kg=resource.capacity_kg - adjusted.free_kg,
            loaded_m3=float(capacity_m3 - adjusted.free_m3),
            remaining_kg=sum(row.remaining_kg for row in ordered_rows),
        ),
        rows=ordered_rows,
    )

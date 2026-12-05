"""Inputs and outputs of the dated shared-voyage planning exercise."""

from math import comb, prod
from typing import Annotated, Literal

from pydantic import Field, model_validator

from contracts.decision import (
    UTC,
    AllocationCase,
    Mass,
    Path,
    Period,
    Receipt,
    Record,
    Resource,
)

Positive = Annotated[int, Field(gt=0)]
Depth = Annotated[float, Field(ge=0, allow_inf_nan=False)]


class ReachDepthEvent(Record):
    event_id: str
    segment: str
    measured_at: UTC
    known_at: UTC
    validity: Period
    depth_cm: Depth
    source_ref: str
    origin_class: Literal["synthetic"] = "synthetic"

    @model_validator(mode="after")
    def published_after_measurement(self):
        if self.known_at < self.measured_at:
            raise ValueError("Sounding cannot be published before measurement")
        return self


class EventTrip(Record):
    path: Path
    empty_draft_cm: Depth
    full_draft_cm: Depth
    fixed_cost_rub: Mass
    source_ref: str
    reserve: bool = False

    @model_validator(mode="after")
    def dated_water_leg(self):
        if self.empty_draft_cm >= self.full_draft_cm:
            raise ValueError("Training draft curve must increase with the load")
        if len(self.path.legs) != 1:
            raise ValueError("The exercise requires one dated water leg per voyage")
        leg = self.path.legs[0]
        if leg.mode != "river" or leg.operation != "sail" or len(leg.resources) != 1:
            raise ValueError("The event exercise models one river carrier per voyage")
        return self


class EventReplanInput(Record):
    as_of: UTC
    revision: str
    manifest: AllocationCase
    fleet: list[Resource]
    trips: list[EventTrip] = Field(min_length=1, max_length=2)
    events: list[ReachDepthEvent]
    unit_kg: Positive
    shortfall_rates: dict[int, Mass]
    receipts: list[Receipt] = Field(default_factory=list)

    @model_validator(mode="after")
    def compatible_inputs(self):
        approved = [t for t in self.trips if not t.reserve]
        if len(approved) != 1 or approved[0].path != self.manifest.demands[0].shipment.baseline:
            raise ValueError("Exactly one candidate must be the approved physical voyage")
        fleet_ids = {resource.id for resource in self.fleet}
        if len(fleet_ids) != len(self.fleet):
            raise ValueError("Duplicate fleet resource")
        ids = {trip.path.id for trip in self.trips}
        resources = {trip.path.legs[0].resources[0] for trip in self.trips}
        if len(ids) != len(self.trips) or len(resources) != len(self.trips) or not resources <= fleet_ids:
            raise ValueError("Each candidate requires a distinct available fleet resource")
        segment = approved[0].path.legs[0].segment
        if any(trip.path.legs[0].segment != segment for trip in self.trips):
            raise ValueError("The exercise uses one physical corridor")
        priorities = {demand.shipment.priority for demand in self.manifest.demands}
        if not priorities <= self.shortfall_rates.keys():
            raise ValueError("Missing shortfall tariff for a cargo priority")
        if any(d.shipment.mass_kg % self.unit_kg or d.planned_kg % self.unit_kg for d in self.manifest.demands):
            raise ValueError("Manifest masses must be divisible by the published planning unit")
        # A lot with q loading units has this many ways of assigning them to
        # the listed voyages or leaving them at the warehouse.
        states = prod(comb(d.shipment.mass_kg // self.unit_kg + len(self.trips), len(self.trips))
                      for d in self.manifest.demands)
        if states > 200_000:
            raise ValueError("This exact exercise supports at most 200,000 assignments before pruning")
        return self


class EventAllocationRow(Record):
    lot: str
    cargo_label: str
    priority: Positive
    requested_kg: Mass
    delivered_kg: Mass
    remaining_kg: Mass
    reasons: list[str]


class EventAssignment(Record):
    lot: str
    kg: Mass


class EventMove(Record):
    path_id: str
    label: str
    resource_id: str
    kg: Mass
    volume_m3: float
    draft_cm: Depth
    latest_start: UTC
    acceptance_at: UTC
    assignments: list[EventAssignment]


class EventPlan(Record):
    strategy: Literal["baseline", "critical", "direct_cost", "total_cost"]
    rows: list[EventAllocationRow]
    moves: list[EventMove]
    delivered_kg: Mass
    critical_shortfall_kg: Mass
    remaining_kg: Mass
    direct_cost_rub: Mass
    shortfall_cost_rub: Mass
    total_cost_rub: Mass
    latest_start: UTC | None
    acceptance_at: UTC | None


class EventTripCheck(Record):
    path_id: str
    label: str
    status: Literal["feasible", "conditional", "excluded", "standby"]
    reasons: list[str]
    depth_cm: Depth | None
    max_kg: Mass | None
    event_id: str | None
    source_ref: str
    event_source_ref: str | None
    latest_start: UTC
    acceptance_at: UTC


class EventReplanResult(Record):
    as_of: UTC
    revision: str
    status: Literal["proposal", "partial", "conditional", "closed", "fulfilled"]
    hard_floor_kg: dict[int, Mass] | None
    baseline: EventPlan
    plans: list[EventPlan]
    trips: list[EventTripCheck]

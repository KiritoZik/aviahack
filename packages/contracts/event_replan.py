"""Versioned input and output of a small joint voyage calculation."""


from __future__ import annotations

from typing import Annotated, Literal

from pydantic import Field, model_validator

from contracts.decision import (
    UTC,
    Action,
    AllocationCase,
    AllocationDemand,
    Evidence,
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


class DepthCondition(Record):
    segment: str
    validity: Period
    known_at: UTC
    source_ref: str
    depth_cm: Depth | None = None
    level_cm: float | None = None
    passport_depth: bool = Field(default=False, exclude_if=lambda value: not value)
    ice_status: Literal["clear", "limited", "unknown"] = "unknown"
    status: Literal["forecast", "scenario", "unknown"] = "forecast"
    wind_m_s: Depth | None = None
    wind_source_ref: str | None = Field(default=None, exclude_if=lambda source: source is None)
    wind_limit_m_s: Depth | None = None
    note: str | None = None
    air_temp_min_c: float | None = None
    air_temp_max_c: float | None = None
    precip_6h_mean_mm: Depth | None = None
    weather_lead_hours: Mass | None = None
    ice_reason: str | None = None


class OperatingScenario(Record):
    scenario_id: str
    weight: Positive
    weather_release_id: str | None = None
    known_at: UTC
    calibration_status: str
    conditions: list[DepthCondition]
    use_for_dispatch: bool = False


class Axle(Record):
    empty_kg: Mass
    cargo_percent: int = Field(ge=0, le=100)
    limit_kg: Positive | None


class RoadVehicle(Record):
    axles: list[Axle] = Field(min_length=1)
    convoy_spacing_m: Positive | None
    source_ref: str

    @model_validator(mode="after")
    def load_distribution(self):
        if sum(axle.cargo_percent for axle in self.axles) != 100:
            raise ValueError("Axle shares must account for the entire cargo load")
        return self


class SeasonalNotice(Record):
    source_sha256: str
    availability_basis: str
    publication_as_listed: str | None
    release_id: str
    section_id: str
    measure: str
    authority: str
    state: str | None = None
    known_at: UTC
    start: UTC
    end: UTC | None
    gross_limit_kg: Positive | None = None
    spacing_m: Positive | None = None
    source_ref: str
    restriction: str


class IceAdmission(Record):
    phenomenon: str
    overlap: Literal["exclude", "requires_confirmation"]
    source_ref: str


class ResourceDisruption(Record):
    event_id: str
    resource_id: str
    validity: Period
    known_at: UTC
    source_ref: str
    availability_basis: Literal["server_receipt", "replay_clock"]


class EventTrip(Record):
    reserve_preparation: bool = Field(default=False, exclude_if=lambda value: not value)
    path: Path
    empty_draft_cm: Depth | None = Field(default=None, exclude_if=lambda v: v is None)
    full_draft_cm: Depth | None = Field(default=None, exclude_if=lambda v: v is None)
    road_vehicle: RoadVehicle | None = Field(default=None, exclude_if=lambda v: v is None)
    ice_admission: IceAdmission | None = Field(default=None, exclude_if=lambda v: v is None)
    air_clearance_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    fixed_cost_rub: Mass
    source_ref: str
    reserve: bool = False
    draft_curves: dict[str, tuple[Depth, Depth]] = Field(default_factory=dict)
    use_scenario_depth: bool = False
    allowed_lots: list[str] | None = None
    per_lot_cap_kg: dict[str, Mass] = Field(default_factory=dict)

    @model_validator(mode="after")
    def draft_curve(self):
        water = any(leg.operation == "sail" for leg in self.path.legs)
        land_or_air = any(leg.operation == "transport" for leg in self.path.legs)
        if not (water or land_or_air):
            raise ValueError("Carrier path requires a scheduled vehicle movement")
        if water and (self.empty_draft_cm is None or self.full_draft_cm is None):
            raise ValueError("Vessel draft curve is required")
        if not water and (self.empty_draft_cm is not None or self.full_draft_cm is not None):
            raise ValueError("Land and air transport have no draft")
        if water and self.empty_draft_cm > self.full_draft_cm:
            raise ValueError("Draft must not decrease with the load")
        if any(empty > full for empty, full in self.draft_curves.values()):
            raise ValueError("Resource draft must not decrease with the load")
        return self


class CarrierManifest(Record):
    known_at: UTC
    source_ref: str
    demands: list[AllocationDemand] = Field(min_length=1)
    approved_paths: dict[str, str]

    @model_validator(mode="after")
    def identifiers(self):
        lots = [d.shipment.lot for d in self.demands]
        if len(set(lots)) != len(lots) or set(lots) != self.approved_paths.keys():
            raise ValueError("Each manifest lot needs a unique approved assignment")
        if any(d.planned_kg > d.shipment.mass_kg for d in self.demands):
            raise ValueError("Allocated cargo exceeds lot mass")
        return self


class EventAssignment(Record):
    lot: str
    kg: Mass


class EventReservation(Period):
    resource_id: str


class EventMove(Record):
    booked_kg: Mass | None = Field(default=None, exclude_if=lambda value: value is None)
    reconciliation_notes: list[str] = Field(default_factory=list, exclude_if=lambda v: not v)
    path_id: str
    label: str
    resource_id: str
    kg: Mass
    volume_m3: float
    draft_cm: Depth | None
    latest_start: UTC
    acceptance_at: UTC
    assignments: list[EventAssignment]
    actions: list[Action] = Field(default_factory=list)
    reservations: list[EventReservation] = Field(default_factory=list)
    leg_limits: list[EventLegLimit] = Field(default_factory=list)
    trip_configuration: EventTrip | None = None


class EventReplanInput(Record):
    as_of: UTC
    revision: str
    manifest: AllocationCase | CarrierManifest
    fleet: list[Resource]
    trips: list[EventTrip] = Field(min_length=1)
    events: list[ReachDepthEvent]
    unit_kg: Positive
    shortfall_rates: dict[int, Mass]
    seasonal_notices: list[SeasonalNotice] = Field(default_factory=list, exclude_if=lambda v: not v)
    disruptions: list[ResourceDisruption] = Field(default_factory=list, exclude_if=lambda v: not v)
    receipts: list[Receipt] = Field(default_factory=list)
    scenarios: list[OperatingScenario] = Field(default_factory=list)
    reports: list[Evidence] = Field(default_factory=list)
    indivisible_lots: list[str] = Field(default_factory=list)
    locked_moves: list[EventMove] = Field(default_factory=list)
    stock_kg_by_node: dict[str, dict[str, Mass]] = Field(default_factory=dict)
    versions: dict[str, str] = Field(default_factory=dict)
    reserve_rule: Literal["approved_manifest_shortfall", "always"] = "approved_manifest_shortfall"
    independent_reserve: bool = False
    reserve_caps_kg: dict[str, Mass] = Field(default_factory=dict)
    protected_priorities: list[Positive] = Field(default_factory=lambda: [1, 2])

    @model_validator(mode="after")
    def compatible_inputs(self):
        approved = {t.path.id for t in self.trips if not t.reserve}
        if isinstance(self.manifest, CarrierManifest):
            if not set(self.manifest.approved_paths.values()) <= approved:
                raise ValueError("Approved assignments must refer to non-reserve candidates")
        elif len(approved) != 1 or self.manifest.demands[0].shipment.baseline.id not in approved:
            raise ValueError("Shared-voyage manifest requires its approved physical voyage")
        fleet_ids = {resource.id for resource in self.fleet}
        if len(fleet_ids) != len(self.fleet):
            raise ValueError("Duplicate fleet resource")
        ids = {trip.path.id for trip in self.trips}
        if len(ids) != len(self.trips):
            raise ValueError("Duplicate candidate path")
        if not {rid for trip in self.trips for leg in trip.path.legs for rid in leg.resources} <= fleet_ids:
            raise ValueError("Each candidate requires known fleet resources")
        priorities = {demand.shipment.priority for demand in self.manifest.demands}
        if not priorities <= self.shortfall_rates.keys():
            raise ValueError("Missing shortfall tariff for a cargo priority")
        if not 0 < len(self.manifest.demands) <= 24 or len(self.trips) > 24:
            raise ValueError("Small exact solver supports at most 24 lots and candidate paths")
        scenario_ids = {scenario.scenario_id for scenario in self.scenarios}
        if len(scenario_ids) != len(self.scenarios):
            raise ValueError("Duplicate operating scenario")
        if sum(scenario.use_for_dispatch for scenario in self.scenarios) > 1:
            raise ValueError("Only one scenario can determine dispatch capacity")
        return self


class EventAllocationRow(Record):
    lot: str
    cargo_label: str
    priority: Positive
    requested_kg: Mass
    delivered_kg: Mass
    remaining_kg: Mass
    reasons: list[str]


class ScenarioCost(Record):
    scenario_id: str
    weather_release_id: str | None
    weight: Positive
    calibration_status: str
    delivered_kg: Mass
    shortfall_cost_rub: Mass
    unconfirmed_kg: Mass = Field(default=0, exclude_if=lambda value: value == 0)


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
    retained_moves: list[EventMove] = Field(default_factory=list)
    scenario_costs: list[ScenarioCost] = Field(default_factory=list)


class EventLegLimit(Period):
    segment: str
    limit_kind: Literal["depth", "ice", "wind", "transfer", "road", "resource", "air"]
    gross_limit_kg: Positive | None = Field(default=None, exclude_if=lambda v: v is None)
    empty_mass_kg: Mass | None = Field(default=None, exclude_if=lambda v: v is None)
    leg_start: UTC | None = Field(default=None, exclude_if=lambda value: value is None)
    leg_end: UTC | None = Field(default=None, exclude_if=lambda value: value is None)
    depth_cm: Depth | None = None
    required_depth_cm: Depth | None = None
    margin_cm: Depth | None = None
    spare_cm: float | None = None
    max_kg: Mass | None = None
    known_at: UTC | None = None
    source_ref: str | None = None
    status: Literal["observed", "scenario", "forecast", "unknown"]
    reason: str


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
    limiting_depth_index: int | None = Field(default=None, ge=0, exclude_if=lambda value: value is None)
    reference_sounding: ReachDepthEvent | None = Field(default=None, exclude_if=lambda value: value is None)
    latest_start: UTC
    acceptance_at: UTC
    leg_limits: list[EventLegLimit] = Field(default_factory=list)


class EventSearchSummary(Record):
    enumerated: Positive
    loading_unit_kg: Positive
    candidate_paths: list[str]


class EventEffect(Record):
    strategy: Literal["critical", "direct_cost", "total_cost"]
    modeled_effect_rub: int
    confirmed_cost_rub: Mass | None = None


class EventReplanResult(Record):
    as_of: UTC
    revision: str
    status: Literal["proposal", "partial", "conditional", "closed", "fulfilled"]
    hard_floor_kg: dict[int, Mass] | None
    baseline: EventPlan
    plans: list[EventPlan]
    trips: list[EventTripCheck]
    same_volume_plans: list[EventPlan] = Field(default_factory=list)
    comparison_volume_kg: Mass | None = None
    effects: list[EventEffect] = Field(default_factory=list)
    search: EventSearchSummary | None = None

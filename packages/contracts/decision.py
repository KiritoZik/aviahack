"""Wire models and immutable, versioned scenario input. Times use UTC."""

from datetime import UTC as utc_timezone
from datetime import date
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)

from contracts.contingency import Contingency, ContingencyCase

UTC = Annotated[
    AwareDatetime, AfterValidator(lambda value: value.astimezone(utc_timezone))
]
Mass = Annotated[int, Field(ge=0)]
Mode = Literal["river", "sea", "road", "air"]
TimingBasis = Literal["expired_schedule"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Period(Record):
    start: UTC
    end: UTC

    @model_validator(mode="after")
    def ordered(self):
        if self.end <= self.start:
            raise ValueError("empty interval")
        return self


class PlanLine(Record):
    version: str
    point: str
    cargo: str
    known_at: UTC
    season_kg: Mass
    # Increments of the calendar obligation.
    schedule: dict[UTC, Mass]


class Receipt(Record):
    debits_kg: dict[str, Mass] = Field(default_factory=dict, exclude_if=lambda v: not v)
    origin_node: str | None = Field(default=None, exclude_if=lambda v: v is None)
    node: str
    act_id: str
    lot: str
    point: str
    cargo: str
    kind: Literal["transfer", "final"]
    kg: Mass
    occurred_at: UTC
    known_at: UTC


class ForecastDay(Record):
    day: date
    estimate_cm: float
    cautious_cm: float | None
    historical_mae_cm: float | None
    persistence_mae_cm: float | None
    n: int = Field(ge=0)
    change_from_observation_cm: float | None = Field(default=None, exclude_if=lambda value: value is None)


class Evidence(Record):
    kind: Literal["observation", "forecast", "historical_outcome"]
    segment: str
    measure: str
    unit: str
    value: str
    issued_at: UTC
    known_at: UTC
    period: Period
    source_ref: str
    quality: str
    daily: list[ForecastDay] | None = Field(default=None, exclude_if=lambda value: value is None)
    observed_at: UTC | None = Field(default=None, exclude_if=lambda value: value is None)


class PaidExpense(Record):
    kind: Literal["paid_expense"]
    decision_id: Annotated[str, Field(pattern=r"^decision-[a-f0-9]{64}$")]
    document_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    source_ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    amount_rub: Annotated[int, Field(gt=0, strict=True)]
    paid_at: UTC
    known_at: UTC

    @model_validator(mode="after")
    def valid_availability(self):
        if self.known_at < self.paid_at:
            raise ValueError("A paid expense cannot be known before payment")
        return self


class StationIceForecast(Record):
    issue_id: str
    river: str
    station: str
    phenomenon: str
    window_label: str
    validity: Period
    known_at: UTC
    availability_basis: str
    source_ref: str


class StationIceReport(Record):
    report_date: date
    occurred_at: UTC | None
    published_at: UTC
    statement: str
    source_ref: str
    rss_ref: str


class StationIceCase(Record):
    kind: Literal["station_ice_case"]
    forecast: StationIceForecast
    report: StationIceReport


class StationIceCheck(Record):
    forecast: StationIceForecast
    report: StationIceReport | None
    reported_inside_window: bool | None


Outcome = Evidence | PaidExpense | StationIceCase


class Booking(Period):
    shipment_id: str
    origin: str | None = Field(default=None, exclude_if=lambda v: v is None)
    destination: str | None = Field(default=None, exclude_if=lambda v: v is None)


class Resource(Record):
    id: str
    carrier: str
    node: str
    available: Period
    approach_to: str
    approach_h: float = Field(ge=0)
    cargoes: list[str]
    capacity_kg: Mass
    capacity_m3: float = Field(ge=0)
    requires: list[str] = Field(default_factory=list)
    bookings: list[Booking]


class Leg(Period):
    section_id: str | None = Field(default=None, exclude_if=lambda v: v is None)
    segment: str
    origin: str
    destination: str
    mode: Mode
    operation: Literal["sail", "transfer", "transport"]
    resources: list[str] = Field(min_length=1)
    window: Period | None
    depth_m: float | None = Field(ge=0)
    draft_m: float | None = Field(ge=0)
    margin_m: float = Field(ge=0)
    bans: list[Period]
    transfer_kg_h: float | None = Field(ge=0)

    @model_validator(mode="after")
    def check_transport_mode(self):
        if self.operation == "transport" and self.mode not in ("air", "road"):
            raise ValueError("Use a sailing operation for water travel")
        return self


class Path(Record):
    id: str
    label: str
    legs: list[Leg] = Field(min_length=1)
    mobilize_h: float = Field(ge=0)
    rate_rub_kg: float = Field(ge=0)
    exposure: int = Field(ge=0)


class Shipment(Record):
    id: str
    lot: str
    point: str
    origin: str
    cargo: str
    priority: int = Field(ge=1)
    mass_kg: int = Field(gt=0)
    volume_m3: float = Field(gt=0)
    deadline: UTC
    reserve_kg: Mass
    reroute_unshipped: bool = False
    baseline: Path
    alternatives: list[Path]
    contingency_paths: list[Path] = Field(default_factory=list, exclude_if=lambda paths: not paths)


class AllocationDemand(Record):
    shipment: Shipment
    cargo_label: str
    planned_kg: Mass


class AllocationCase(Record):
    known_at: UTC
    resource_id: str
    source_ref: str
    demands: list[AllocationDemand] = Field(min_length=1)

    @model_validator(mode="after")
    def check_manifest(self):
        for identifiers in ([d.shipment.id for d in self.demands], [d.shipment.lot for d in self.demands]):
            if len(identifiers) != len(set(identifiers)):
                raise ValueError("Duplicate shipment or lot in shared manifest")
        if any(d.planned_kg > d.shipment.mass_kg for d in self.demands):
            raise ValueError("Allocated cargo exceeds lot mass")
        legs = self.demands[0].shipment.baseline.legs
        if any(leg.resources != [self.resource_id] or leg.operation != "sail" for leg in legs):
            raise ValueError("Shared voyage must use exactly its declared vessel")
        if any(d.shipment.baseline.legs != legs for d in self.demands):
            raise ValueError("All allocations must refer to the same voyage")
        return self


class AllocationLoad(Record):
    loaded_kg: Mass
    loaded_m3: float = Field(ge=0)
    remaining_kg: Mass


class AllocationRow(Record):
    shipment_id: str
    lot: str
    cargo: str
    cargo_label: str
    priority: int = Field(ge=1)
    requested_kg: Mass
    baseline_kg: Mass
    adjusted_kg: Mass
    remaining_kg: Mass
    reasons: list[str]


class Allocation(Record):
    resource_id: str
    capacity_kg: Mass
    capacity_m3: float = Field(ge=0)
    period: Period
    source_ref: str
    protected_bookings: list[Booking]
    baseline: AllocationLoad
    adjusted: AllocationLoad
    rows: list[AllocationRow]


class HydroReading(Record):
    day: date
    known_at: UTC
    level_cm: float | None
    depth_cm: float | None
    source_ref: str


class ReachSeries(Record):
    segment: str
    gauge: str
    local_offset_h: int = Field(ge=-12, le=14)
    readings: list[HydroReading]


class StationBulletin(Record):
    day: date
    known_at: UTC
    source_ref: str
    levels_cm: dict[str, float]


class StationLevels(Record):
    river: str
    local_offset_h: int = Field(ge=-12, le=14)
    gauges: dict[str, str]
    availability_basis: str
    bulletins: list[StationBulletin]


class StationObservation(Record):
    day: date
    known_at: UTC
    source_ref: str
    level_cm: float


class StationLevelForecast(Record):
    point: str
    as_of: UTC
    revision: str
    river: str | None = None
    gauge: str | None = None
    availability_basis: str | None = None
    latest: StationObservation | None = None
    observation_count: int = Field(default=0, ge=0)
    forecast: Evidence | None = None
    missing_reason: Literal["no_station_data", "no_known_observations", "stale_observations"] | None = None


class PublishedFact(Record):
    scope: str
    measure: str
    value_t: float = Field(ge=0, allow_inf_nan=False)
    as_at: UTC
    known_at: UTC
    source_ref: str
    quality: str


class Bundle(Record):
    id: str
    known_at: UTC
    origin_class: Literal["synthetic"]
    points: dict[str, str]
    cargos: dict[str, str]
    complete_pairs: list[tuple[str, str]]
    plans: list[PlanLine]
    receipts: list[Receipt]
    resources: list[Resource]
    shipment: Shipment
    allocation: AllocationCase | None = None
    ice_window_shift_days: int = Field(default=0, ge=-30, le=30, exclude_if=lambda v: v == 0)
    companion_demands: list[AllocationDemand] = Field(default_factory=list, exclude_if=lambda v: not v)
    carrier_template: str | None = Field(default=None, exclude_if=lambda v: v is None)
    contingency: ContingencyCase | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence: list[Evidence]
    hydro: list[ReachSeries] = Field(default_factory=list)
    station_levels: StationLevels | None = Field(default=None, exclude_if=lambda value: value is None)
    published_facts: list[PublishedFact] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_identifiers_and_stock(self):
        shipment = self.shipment
        paths = [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]
        for ids in ([r.id for r in self.resources], [p.id for p in paths]):
            if len(set(ids)) != len(ids):
                raise ValueError("Duplicate resource or path identifier")
        if self.allocation and self.allocation.resource_id not in {r.id for r in self.resources}:
            raise ValueError("Shared vessel missing from fleet")
        if self.companion_demands:
            if self.allocation is not None:
                raise ValueError("Choose one manifest for companion shipments")
            lots = [shipment.lot, *(d.shipment.lot for d in self.companion_demands)]
            if len(set(lots)) != len(lots):
                raise ValueError("Each companion shipment requires its own lot")
            if any(d.shipment.point not in self.points or d.shipment.cargo not in self.cargos
                   for d in self.companion_demands):
                raise ValueError("Unknown recipient or cargo in the manifest")
        emergency_ids = {trip.path_id for trip in self.contingency.emergency} if self.contingency else set()
        if emergency_ids != {path.id for path in shipment.contingency_paths}:
            raise ValueError("Each emergency path must have matching contingency metadata")
        if shipment.reserve_kg > shipment.mass_kg:
            raise ValueError("Independent reserve exceeds shipment mass")
        if any(e.kind == "historical_outcome" for e in self.evidence):
            raise ValueError("Historical outcomes belong in evaluation evidence")
        return self


class Totals(Record):
    plan_version: str | None
    season_kg: Mass | None
    due_kg: Mass | None
    accepted_kg: Mass | None
    gap_kg: Mass | None
    remaining_kg: Mass | None
    completeness: Literal["complete", "unknown"]
    missing_reason: str | None


class Action(Record):
    segment: str
    origin: str
    destination: str
    mode: Mode
    operation: str
    resources: list[str]
    start: UTC
    end: UTC


class Option(Record):
    id: str
    label: str
    status: Literal["feasible", "conditional", "excluded"]
    kg: Mass
    volume_m3: float
    remaining_request_kg: Mass
    cost_rub: int
    acceptance_at: UTC
    latest_start: UTC
    exposure: int
    reasons: list[str]
    actions: list[Action]


class Strategy(Record):
    strategy: Literal["deliverability", "cost", "time"]
    path_id: str
    deadline_kg: Mass
    remaining_kg: Mass
    total_cost_rub: int
    final_at: UTC


class Risk(Record):
    shipment_id: str
    lot: str
    priority: int
    deadline: UTC
    segment: str
    expected_kg: Mass | None
    shortfall_kg: Mass | None
    latest_start: UTC | None
    slack_h: float | None
    timing_basis: TimingBasis | None = Field(default=None, exclude_if=lambda value: value is None)
    status: Literal["proposal", "conditional", "no_solution", "fulfilled"]
    basis: str
    source_refs: list[str]
    missing: list[str]
    baseline: Option
    options: list[Option]
    strategies: list[Strategy]


class PassageDepthEstimate(Record):
    segment: str
    path_id: str
    path_label: str
    start: UTC
    end: UTC
    first_date: date
    last_date: date
    required_depth_cm: float | None = Field(ge=0, allow_inf_nan=False)
    probability: float | None = Field(ge=0, le=1, allow_inf_nan=False)
    matching_cases: int | None = Field(ge=0)
    calibration_cases: int = Field(ge=0)


class LotState(Record):
    lot_id: str
    point: str
    cargo: str
    obligation_kg: Mass
    accepted_kg: Mass
    remaining_kg: Mass
    locations_kg: dict[str, Mass]


class ScheduledLeg(Action):
    carriers: list[str]
    draft_cm: float | None


class ScheduledVoyage(Record):
    lot: str
    path_id: str
    label: str
    deadline: UTC
    baseline: bool
    actions: list[ScheduledLeg]


class Snapshot(Record):
    scheduled_voyages: list[ScheduledVoyage] = Field(default_factory=list, exclude_if=lambda v: not v)
    lot_states: list[LotState] = Field(default_factory=list, exclude_if=lambda v: not v)
    scenario_id: str
    snapshot_id: str
    revision: str | None = Field(default=None, exclude_if=lambda v: v is None)
    allocation: Allocation | None = Field(default=None, exclude_if=lambda v: v is None)
    contingency: Contingency | None = Field(default=None, exclude_if=lambda v: v is None)
    as_of: UTC
    point: str
    cargo: str
    points: dict[str, str]
    cargos: dict[str, str]
    origin_class: Literal["synthetic"]
    totals: Totals
    receipts: list[Receipt]
    evidence: list[Evidence]
    risk: Risk | None
    published_facts: list[PublishedFact] = Field(default_factory=list, exclude_if=lambda facts: not facts)
    depth_windows: list[PassageDepthEstimate] = Field(default_factory=list, exclude_if=lambda windows: not windows)


class HydroCheck(Record):
    segment: str
    target_date: date
    path_id: str
    path_label: str
    forecast_issued_at: UTC
    forecast_source_ref: str
    forecast_depth_cm: float
    cautious_depth_cm: float | None
    actual_depth_cm: float | None
    actual_available_at: UTC | None
    actual_source_ref: str | None
    required_depth_cm: float | None
    forecast_passable: bool | None
    actual_passable: bool | None
    same_condition: bool | None
    historical_mae_cm: float | None
    persistence_mae_cm: float | None
    n: int = Field(ge=0)


class HydroValidation(Record):
    segment: str
    target_date: date
    horizon_days: int = Field(ge=1)
    forecast_issued_at: UTC
    forecast_source_ref: str
    forecast_depth_cm: float
    cautious_depth_cm: float | None
    actual_depth_cm: float | None
    actual_available_at: UTC | None
    actual_source_ref: str | None
    absolute_error_cm: float | None
    historical_mae_cm: float | None
    persistence_mae_cm: float | None
    n: int = Field(ge=0)


class Evaluation(Record):
    ice_checks: list[StationIceCheck] = Field(default_factory=list, exclude_if=lambda rows: not rows)
    published_facts: list[PublishedFact] = Field(default_factory=list)
    later_published_facts: list[PublishedFact] = Field(default_factory=list)
    outcome_revision: str | None = Field(default=None, exclude_if=lambda v: v is None)
    hydro_checks: list[HydroCheck] = Field(default_factory=list)
    hydro_validation: list[HydroValidation] = Field(default_factory=list, exclude_if=lambda validation: not validation)
    snapshot_id: str
    evidence_known: list[Evidence]
    observed: list[Evidence] = Field(default_factory=list)
    later: list[Evidence]
    baseline_kg: Mass | None
    alternatives: list[Strategy]
    comparison_basis: str

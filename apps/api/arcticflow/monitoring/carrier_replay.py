from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from contracts.decision import UTC, Bundle, PaidExpense, Period, Receipt, Record
from contracts.event_replan import EventPlan, EventReplanInput, EventReplanResult, ReachDepthEvent
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import YANA_CORRIDOR

from arcticflow.monitoring.carrier_ledger import digest, record_id

LABEL = "Северный Альянс"
SCENARIO_ID = "yana-food-v2"
POLICY_VERSION = "carrier-policy-v2"
ALGORITHM_VERSION = "carrier-exact-v5"
SEASONAL_ALGORITHM = "carrier-seasonal-v6"
PREVIOUS_SEASONAL_ALGORITHM = "carrier-seasonal-v5"

Identifier = Annotated[str, Field(min_length=1, max_length=80)]
Source = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Strategy = Literal["baseline", "critical", "direct_cost", "total_cost"]


def ordered_clock(occurred_at: datetime, published_at: datetime, known_at: datetime) -> None:
    if not occurred_at <= published_at <= known_at:
        raise ValueError("Соблюдайте порядок времени события, публикации и доступа в сценарии")


class Observation(Record):
    observed_at: UTC
    published_at: UTC
    known_at: UTC
    depth_cm: float = Field(strict=True, ge=0, le=1000, allow_inf_nan=False)
    source_ref: Source

    @model_validator(mode="after")
    def clock_order(self):
        ordered_clock(self.observed_at, self.published_at, self.known_at)
        return self


class ManualSounding(Observation):
    schema_version: Literal[2]
    segment: Annotated[str, Field(min_length=1)]
    validity: Period

    @model_validator(mode="after")
    def valid_since_measurement(self):
        if self.validity.start < self.observed_at:
            raise ValueError("Период действия должен начинаться не раньше измерения")
        return self


class ReplayObservation(Observation):
    id: Identifier
    segment: str = YANA_CORRIDOR
    schema_version: Literal[2] | None = Field(default=None, exclude_if=lambda value: value is None)
    validity: Period | None = Field(default=None, exclude_if=lambda value: value is None)
    origin_class: Literal["synthetic"] = "synthetic"
    availability_basis: Literal["replay_clock"] = "replay_clock"
    received_at: UTC | None = None


class SoundingReach(Period):
    segment: str
    trips: list[str]


class SoundingReaches(Record):
    source_revision: str
    reaches: list[SoundingReach]


class SnapshotRequest(Record):
    scenario_id: str = SCENARIO_ID
    point: str | None = None
    cargo: str | None = None
    as_of: UTC
    event_id: Identifier | None = None


class ReplaySnapshot(SnapshotRequest):
    id: Identifier
    scenario_id: str
    origin_class: Literal["synthetic"] = "synthetic"
    prior_event_id: Identifier | None = None
    revision: str
    source_revision: str
    policy_version: str
    versions: dict[str, str] = Field(default_factory=dict)
    resource_revision: int


class Job(Record):
    id: Identifier
    snapshot_id: Identifier
    status: Literal["queued", "running", "succeeded", "failed"]
    error: str | None = None


class RunRequest(Record):
    snapshot_id: Identifier


class Preview(Record):
    as_of: UTC
    event: ReplayObservation | None
    before: EventReplanResult
    after: EventReplanResult


class Demo(Record):
    label: str
    as_of: UTC
    observation: Observation
    preview: Preview


class Run(RunRequest):
    id: Identifier
    preview: Preview


class DecisionRequest(Record):
    planning_run_id: Identifier
    strategy: Strategy
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class ReplayDecision(DecisionRequest):
    scenario_id: str = SCENARIO_ID
    id: Identifier
    snapshot_id: Identifier
    origin_class: Literal["synthetic"] = "synthetic"
    actor: str
    as_of: UTC
    decided_at: UTC
    plan: EventPlan


class StoredReplay(Record):
    run: Run
    decision: ReplayDecision | None = None


class ConfirmedCosts(Record):
    decision_id: Identifier
    outcome_revision: str
    as_of: UTC | None = None
    confirmed_cost_rub: int | None = None
    documents: list[PaidExpense]


class ExecutionRequest(Record):
    use_registration_clock: bool = Field(default=False, exclude_if=lambda value: not value)
    kind: Literal["final", "transfer", "arrival"] = "final"
    node: str | None = None
    path_id: str | None = None
    decision_id: Identifier
    lot_id: Identifier
    accepted_kg: int = Field(strict=True, gt=0)
    occurred_at: UTC
    published_at: UTC
    known_at: UTC
    source_ref: Source

    @model_validator(mode="after")
    def clock_order(self):
        ordered_clock(self.occurred_at, self.published_at, self.known_at)
        return self


class ReplayExecution(ExecutionRequest):
    point: str | None = None
    cargo: str | None = None
    path_debits_kg: dict[str, dict[str, int]] = Field(default_factory=dict)
    debits_kg: dict[str, int] = Field(default_factory=dict)
    path_allocations_kg: dict[str, int] = Field(default_factory=dict)
    id: Identifier
    scenario_id: str = SCENARIO_ID
    origin_node: str | None = None
    origin_class: Literal["synthetic"] = "synthetic"
    availability_basis: Literal["replay_clock", "server_receipt"] = "replay_clock"
    actor: str
    received_at: UTC


BASE_OBSERVATION = Observation(
    observed_at="2026-09-21T22:00:00Z",
    published_at="2026-09-22T00:00:00Z",
    known_at="2026-09-22T00:00:00Z",
    depth_cm=135,
    source_ref="Учебный исходный промер № 1399. Сценарий «Северный Альянс».",
)
DEMO_OBSERVATION = Observation(
    observed_at="2026-09-22T03:00:00Z",
    published_at="2026-09-22T03:15:00Z",
    known_at="2026-09-22T03:30:00Z",
    depth_cm=104,
    source_ref="Учебный внеочередной промер № 1399. Сценарий «Северный Альянс».",
)


def replay_observation(observation: Observation | ManualSounding, received_at: datetime | None = None) -> ReplayObservation:
    values = observation.model_dump(mode="json")
    identity = {key: values[key] for key in ("observed_at", "published_at", "source_ref")}
    identity["segment"] = values.get("segment", YANA_CORRIDOR)
    if isinstance(observation, ManualSounding):
        identity["schema_version"] = observation.schema_version
    return ReplayObservation(
        **observation.model_dump(),
        id=record_id("event", identity),
        received_at=received_at,
    )


def input_pair(
    bundle: Bundle,
    as_of: datetime,
    observation: ReplayObservation | None,
    prior_executions: list[dict],
    prior_observation: ReplayObservation | None = None,
    locked_moves: list | None = None,
    reservations: dict | None = None,
    *,
    earlier_observations: tuple[ReplayObservation, ...] = (),
    later_observations: tuple[ReplayObservation, ...] = (),
    seasonal_edition=None,
    disruptions=(),
) -> tuple[EventReplanInput, EventReplanInput]:
    from logistics.routing.event_replan_fixture import prepare_carrier_case
    from forecast.operating import build_operating_scenarios
    from arcticflow.monitoring.facts import available_stock, with_executions

    case = prepare_carrier_case(bundle)
    if reservations:
        from dataclasses import replace
        case = replace(case, fleet=[r.model_copy(update={"bookings": [*r.bookings, *reservations.get(r.id, [])]})
                                    for r in case.fleet])
    manifest, trips = case.manifest, case.trips
    if manifest.known_at > as_of:
        raise ValueError("Манифест перевозчика ещё не доступен к срезу")
    sailing_legs = case.river_legs
    depth_legs = [leg for trip in trips if trip.use_scenario_depth for leg in trip.path.legs
                  if leg.mode == "river" and leg.operation == "sail"]
    ends = {}
    for leg in sailing_legs:
        ends[leg.segment] = max(leg.end, ends.get(leg.segment, leg.end))

    def sounding(item: ReplayObservation) -> ReachDepthEvent:
        validity = item.validity
        if validity is None:
            valid_until = ends.get(item.segment)
            if valid_until is None or item.observed_at >= valid_until:
                raise ValueError("Промер сделан вне интервала учебных рейсов на этом участке")
            validity = Period(start=item.observed_at, end=valid_until)
        return ReachDepthEvent(
            event_id=item.id, segment=item.segment, measured_at=item.observed_at,
            known_at=item.known_at, validity=validity,
            depth_cm=item.depth_cm, source_ref=item.source_ref,
        )

    lots = {item.shipment.lot for item in manifest.demands}
    state = with_executions(bundle, prior_executions, as_of)
    receipts = [r for r in state.receipts if r.lot in lots]
    stock = available_stock(state, as_of, locked_moves or [], trips, prior_executions)
    notices = []
    if case.specification.seasonal:
        from arcticflow.monitoring.seasonal import notices_at
        notices = notices_at(case, as_of, bundle.ice_window_shift_days, seasonal_edition)
        scenarios = [item for item in case.specification.scenario_weather if item.known_at <= as_of]
    else:
        scenarios = build_operating_scenarios(
            bundle, as_of, dispatch_wind_limits=case.dispatch_wind_limits, weather_region=case.weather_region,
            sailing_legs=sailing_legs, depth_legs=depth_legs, depth_known_at=manifest.known_at,
        )
    baseline = replay_observation(BASE_OBSERVATION)
    fallback = [sounding(baseline)] if bundle.id == SCENARIO_ID and baseline.known_at <= as_of else []
    def known_soundings(items):
        visible = [item for item in items if item is not None and item.known_at <= as_of]
        # The original format replaces the previous inferred window. Explicit windows can coexist.
        latest_legacy = next((item for item in reversed(visible) if item.validity is None), None)
        return [*fallback, *(sounding(item) for item in visible if item.validity is not None or item is latest_legacy)]

    before_observations = (*earlier_observations, prior_observation)
    before_events = known_soundings((*before_observations, *later_observations))
    after_events = known_soundings((*before_observations, observation, *later_observations))

    def make_input(events, documents, outages):
        versioned = case.make_input(
            as_of=as_of, revision=POLICY_VERSION, events=events, receipts=receipts,
            seasonal_notices=documents, disruptions=outages, scenarios=scenarios,
            locked_moves=locked_moves or [], stock_kg_by_node=stock,
            reports=[e for e in bundle.evidence if e.kind != "historical_outcome" and max(e.known_at, e.issued_at) <= as_of],
        )
        if bundle.ice_window_shift_days:
            versioned.versions = {**versioned.versions, "ice_experiment": f"window-shift-{bundle.ice_window_shift_days}d-v1"}
        return versioned.model_copy(update={"revision": digest(versioned.model_dump(mode="json"))})

    before_notices = notices
    outages = [item for item in disruptions if case.specification.seasonal and item.known_at <= as_of]
    before_outages = outages
    if observation is None and (notices or outages):
        latest = max(row.known_at for row in [*notices, *outages])
        before_notices = [row for row in notices if row.known_at < latest]
        before_outages = [row for row in outages if row.known_at < latest]
    return make_input(before_events, before_notices, before_outages), make_input(after_events, notices, outages)


def calculate_preview(
    before: EventReplanInput, after: EventReplanInput, observation: ReplayObservation | None, *, algorithm=ALGORITHM_VERSION,
) -> Preview:
    historical = {"carrier-exact-v2", "carrier-exact-v3", "carrier-exact-v4", PREVIOUS_SEASONAL_ALGORITHM}
    if algorithm not in historical | {ALGORITHM_VERSION, SEASONAL_ALGORITHM}:
        raise ValueError(f"Недоступна версия алгоритма {algorithm}")
    rules = {
        "legacy_v2": algorithm == "carrier-exact-v2",
        "legacy_full_leg_depth": algorithm in {"carrier-exact-v2", "carrier-exact-v3"},
        "legacy_explanations": algorithm in historical,
    }
    previous = solve_event_replan(before, **rules)
    changed = solve_event_replan(after, **rules) if after.revision != before.revision else previous
    return Preview(as_of=before.as_of, event=observation, before=previous, after=changed)

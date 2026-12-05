from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, StringConstraints, model_validator

from contracts.decision import UTC, Bundle, Period, Receipt, Record
from contracts.event_replan import EventPlan, EventReplanInput, EventReplanResult, ReachDepthEvent
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import YANA_CORRIDOR, YANA_SHORTFALL_RATES, YANA_UNIT_KG, prepare_yana_case

from arcticflow.monitoring.carrier_ledger import digest, record_id

LABEL = "Северный Альянс"
SCENARIO_ID = "yana-food-v2"
POLICY_VERSION = "yana-carrier-replay-v1"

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


class ReplayObservation(Observation):
    id: Identifier
    segment: str = YANA_CORRIDOR
    origin_class: Literal["synthetic"] = "synthetic"
    availability_basis: Literal["replay_clock"] = "replay_clock"
    received_at: UTC | None = None


class SnapshotRequest(Record):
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
    resource_revision: int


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
    id: Identifier
    snapshot_id: Identifier
    origin_class: Literal["synthetic"] = "synthetic"
    actor: str
    as_of: UTC
    decided_at: UTC
    plan: EventPlan


class ExecutionRequest(Record):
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
    id: Identifier
    kind: Literal["final"] = "final"
    origin_class: Literal["synthetic"] = "synthetic"
    availability_basis: Literal["replay_clock"] = "replay_clock"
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


def replay_observation(observation: Observation, received_at: datetime | None = None) -> ReplayObservation:
    values = observation.model_dump(mode="json")
    identity = {key: values[key] for key in ("observed_at", "published_at", "source_ref")}
    return ReplayObservation(
        **observation.model_dump(),
        id=record_id("event", {"segment": YANA_CORRIDOR, **identity}),
        received_at=received_at,
    )


def input_pair(
    bundle: Bundle,
    as_of: datetime,
    observation: ReplayObservation | None,
    prior_executions: list[dict],
    prior_observation: ReplayObservation | None = None,
) -> tuple[EventReplanInput, EventReplanInput]:
    manifest, fleet, trips = prepare_yana_case(bundle)
    if manifest.known_at > as_of:
        raise ValueError("Манифест перевозчика ещё не доступен к срезу")
    valid_until = max(leg.end for trip in trips for leg in trip.path.legs)

    def sounding(item: ReplayObservation) -> ReachDepthEvent:
        if item.observed_at >= valid_until:
            raise ValueError("Промер сделан после интервала учебных рейсов")
        return ReachDepthEvent(
            event_id=item.id, segment=item.segment, measured_at=item.observed_at,
            known_at=item.known_at, validity=Period(start=item.observed_at, end=valid_until),
            depth_cm=item.depth_cm, source_ref=item.source_ref,
        )

    demand_by_lot = {item.shipment.lot: item.shipment for item in manifest.demands}
    receipts = [record for record in bundle.receipts if record.lot in demand_by_lot and record.known_at <= as_of and record.occurred_at <= as_of]
    for row in prior_executions:
        execution = ReplayExecution.model_validate(row)
        shipment = demand_by_lot.get(execution.lot_id)
        if shipment is not None and execution.known_at <= as_of:
            receipts.append(Receipt(
                node=shipment.point, point=shipment.point, cargo=shipment.cargo, lot=shipment.lot,
                act_id=execution.id, kind="final", kg=execution.accepted_kg,
                occurred_at=execution.occurred_at, known_at=execution.known_at,
            ))
    baseline = replay_observation(BASE_OBSERVATION)
    fallback = [sounding(baseline)] if baseline.known_at <= as_of else []
    before_events = [*fallback, sounding(prior_observation)] if prior_observation and prior_observation.known_at <= as_of else fallback
    after_events = [*fallback, sounding(observation)] if observation and observation.known_at <= as_of else before_events

    def make_input(events):
        versioned = EventReplanInput(
            as_of=as_of, revision=POLICY_VERSION, manifest=manifest, fleet=fleet,
            trips=trips, events=events, unit_kg=YANA_UNIT_KG, shortfall_rates=YANA_SHORTFALL_RATES, receipts=receipts,
        )
        return versioned.model_copy(update={"revision": digest(versioned.model_dump(mode="json"))})

    return make_input(before_events), make_input(after_events)


def calculate_preview(
    before: EventReplanInput, after: EventReplanInput, observation: ReplayObservation | None,
) -> Preview:
    previous = solve_event_replan(before)
    changed = solve_event_replan(after) if after.revision != before.revision else previous
    return Preview(as_of=before.as_of, event=observation, before=previous, after=changed)

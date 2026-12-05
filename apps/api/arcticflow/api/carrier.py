from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Annotated

from contracts.decision import UTC, Bundle
from contracts.event_replan import EventReplanInput
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import OperationalError

from arcticflow.api.pilot import pilot_actor
from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import (
    BASE_OBSERVATION, DEMO_OBSERVATION, LABEL, POLICY_VERSION, SCENARIO_ID,
    DecisionRequest, Demo, ExecutionRequest, Observation, Preview, ReplayDecision,
    ReplayExecution, ReplayObservation, ReplaySnapshot, Run, RunRequest, SnapshotRequest,
    calculate_preview, input_pair, replay_observation,
)
from arcticflow.monitoring.catalog import active_revisions, release_query

router = APIRouter(prefix="/api/v1/carrier", tags=["carrier-replay"])
Actor = Annotated[str, Depends(pilot_actor)]


@contextmanager
def database(*, write=False):
    try:
        with (engine.begin() if write else engine.connect()) as connection:
            yield connection
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error


def load_source(connection, *, lock=False):
    query = release_query(SCENARIO_ID, None)
    if lock:
        query = query.with_for_update(of=active_revisions)
    row = connection.execute(query).mappings().one_or_none()
    if row is None:
        raise HTTPException(404, "carrier_scenario_unavailable")
    return row


def required_record(connection, stage: str, identifier: str) -> dict:
    row = ledger.read_record(connection, stage, identifier)
    if row is None:
        raise HTTPException(404, f"carrier_{stage}_not_found")
    return row


def prepare(
    bundle: Bundle, as_of: datetime, event: ReplayObservation | None, executions: list[dict],
    prior: ReplayObservation | None = None,
):
    try:
        return input_pair(bundle, as_of, event, executions, prior)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def require_new_observation(bundle: Bundle, observation: ReplayObservation) -> None:
    if observation.observed_at < BASE_OBSERVATION.known_at:
        raise HTTPException(422, "carrier_observation_precedes_replay")
    # Validate that the replay fixture can use this sounding before admitting it to the ledger.
    prepare(bundle, observation.known_at, observation, [])


@router.post("/preview", response_model=Preview)
def preview_observation(observation: Observation, as_of: UTC | None = None):
    cutoff = as_of or observation.known_at
    with database() as connection:
        bundle = Bundle.model_validate(load_source(connection)["bundle"])
    event = replay_observation(observation)
    require_new_observation(bundle, event)
    visible = event if event.known_at <= cutoff else None
    before, after = prepare(bundle, cutoff, visible, [])
    return calculate_preview(before, after, visible)


@router.get("/demo", response_model=Demo)
def demo():
    preview = preview_observation(DEMO_OBSERVATION)
    return Demo(label=LABEL, as_of=preview.as_of, observation=DEMO_OBSERVATION, preview=preview)


@router.post("/events", response_model=ReplayObservation)
def register_observation(observation: Observation, actor: Actor):
    event = replay_observation(observation, datetime.now(timezone.utc))
    submitted = observation.model_dump(mode="json")
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, "event", event.id)
        if existing is not None:
            if any(existing[key] != value for key, value in submitted.items()):
                raise HTTPException(409, "carrier_event_conflict")
            return existing
        require_new_observation(Bundle.model_validate(load_source(connection)["bundle"]), event)
        ledger.append_record(connection, "event", actor, event.model_dump(mode="json"), known_at=event.known_at)
    return event


@router.post("/snapshots", response_model=ReplaySnapshot)
def create_snapshot(request: SnapshotRequest, actor: Actor):
    with database(write=True) as connection:
        resource_revision = ledger.lock_workspace(connection)
        source = load_source(connection)
        latest = ledger.latest_event(connection, request.as_of)
        requested = required_record(connection, "event", request.event_id) if request.event_id else None
        event = ReplayObservation.model_validate(requested or latest) if (requested or latest) else None
        if event is not None and event.known_at > request.as_of:
            event = ReplayObservation.model_validate(latest) if latest else None
        previous = ledger.latest_event(connection, request.as_of, before_id=event.id) if event else None
        prior = ReplayObservation.model_validate(previous) if previous else None

        before, after = prepare(
            Bundle.model_validate(source["bundle"]), request.as_of, event, ledger.executions(connection, request.as_of), prior,
        )
        revision = ledger.digest({
            "source": source["digest"], "policy": POLICY_VERSION,
            "before": before.revision, "after": after.revision,
        })
        snapshot = ReplaySnapshot(
            id=ledger.record_id("snapshot", revision), scenario_id=SCENARIO_ID, event_id=event.id if event else None,
            prior_event_id=prior.id if prior else None,
            as_of=request.as_of, revision=revision, source_revision=source["digest"],
            policy_version=POLICY_VERSION, resource_revision=resource_revision,
        )
        existing = ledger.read_record(connection, "snapshot", snapshot.id)
        if existing is not None:
            return {key: existing[key] for key in ReplaySnapshot.model_fields}
        ledger.append_record(connection, "snapshot", actor, {
            **snapshot.model_dump(mode="json"),
            "before_input": before.model_dump(mode="json"),
            "after_input": after.model_dump(mode="json"),
            "event": event.model_dump(mode="json") if event else None,
        }, parent_id=snapshot.event_id)
    return snapshot


@router.post("/planning-runs", response_model=Run)
def create_run(request: RunRequest, actor: Actor):
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        snapshot = required_record(connection, "snapshot", request.snapshot_id)
        identifier = ledger.record_id("run", request.snapshot_id)
        existing = ledger.read_record(connection, "run", identifier)
        if existing is not None:
            return existing
        if snapshot["policy_version"] != POLICY_VERSION:
            raise HTTPException(409, "carrier_policy_changed")
        before = EventReplanInput.model_validate(snapshot["before_input"])
        after = EventReplanInput.model_validate(snapshot["after_input"])
        event = ReplayObservation.model_validate(snapshot["event"]) if snapshot["event"] else None
        run = Run(id=identifier, snapshot_id=request.snapshot_id, preview=calculate_preview(before, after, event))
        ledger.append_record(connection, "run", actor, run.model_dump(mode="json"), parent_id=request.snapshot_id)
    return run


@router.get("/planning-runs/{run_id}", response_model=Run)
def get_run(run_id: str, actor: Actor, response: Response):
    with database() as connection:
        response.headers["Cache-Control"] = "no-store"
        return required_record(connection, "run", run_id)


def manifest_has_commitments(connection, as_of: datetime) -> bool:
    accepted = Counter()
    for event in ledger.executions(connection, as_of):
        accepted[event["decision_id"]] += event["accepted_kg"]
    return any(plan["plan"]["delivered_kg"] > accepted[plan["id"]] for plan in ledger.decisions(connection))


@router.post("/decisions", response_model=ReplayDecision)
def register_decision(request: DecisionRequest, actor: Actor):
    identifier = ledger.record_id("decision", request.planning_run_id)
    submitted = request.model_dump(mode="json")
    with database(write=True) as connection:
        resource_revision = ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, "decision", identifier)
        if existing is not None:
            if any(existing[key] != value for key, value in submitted.items()):
                raise HTTPException(409, "carrier_decision_conflict")
            return existing
        run = Run.model_validate(required_record(connection, "run", request.planning_run_id))
        snapshot = required_record(connection, "snapshot", run.snapshot_id)
        source = load_source(connection, lock=True)
        newest_event = ledger.latest_event(connection, run.preview.as_of)
        newest_event_id = newest_event["id"] if newest_event else None
        if (
            snapshot["resource_revision"] != resource_revision
            or snapshot["source_revision"] != source["digest"]
            or snapshot["policy_version"] != POLICY_VERSION
            or snapshot["event_id"] != newest_event_id
        ):
            raise HTTPException(409, "carrier_snapshot_stale")
        if manifest_has_commitments(connection, run.preview.as_of):
            raise HTTPException(409, "carrier_manifest_already_assigned")
        result = run.preview.after
        plan = next((candidate for candidate in [result.baseline, *result.plans] if candidate.strategy == request.strategy), None)
        if plan is None:
            raise HTTPException(422, "carrier_strategy_unavailable")
        decision = ReplayDecision(
            **request.model_dump(), id=identifier, snapshot_id=run.snapshot_id, actor=actor,
            as_of=run.preview.as_of, decided_at=datetime.now(timezone.utc), plan=plan,
        )
        ledger.append_record(connection, "decision", actor, decision.model_dump(mode="json"), parent_id=run.id)
        ledger.advance_workspace(connection)
    return decision


def verify_execution_order(inputs: EventReplanInput, decision: ReplayDecision, request: ExecutionRequest, registered: list[dict]):
    start_by_path = {trip.path.id: trip.path.legs[0].start for trip in inputs.trips}
    arrivals = [(request.occurred_at, request.accepted_kg)]
    arrivals.extend((datetime.fromisoformat(item["occurred_at"]), item["accepted_kg"]) for item in registered)
    eligible = [
        (start_by_path[move.path_id], assignment.kg)
        for move in decision.plan.moves
        for assignment in move.assignments if assignment.lot == request.lot_id
    ]
    accepted = 0
    for occurred_at, mass in sorted(arrivals):
        accepted += mass
        if accepted > sum(kg for start, kg in eligible if start <= occurred_at):
            raise HTTPException(422, "carrier_acceptance_precedes_shipment")


@router.post("/execution-events", response_model=ReplayExecution)
def register_execution(request: ExecutionRequest, actor: Actor):
    identifier = ledger.record_id("execution", {"lot_id": request.lot_id, "source_ref": request.source_ref})
    submitted = request.model_dump(mode="json")
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, "execution", identifier)
        if existing is not None:
            if any(existing[key] != value for key, value in submitted.items()):
                raise HTTPException(409, "carrier_execution_conflict")
            return existing
        decision = ReplayDecision.model_validate(required_record(connection, "decision", request.decision_id))
        snapshot = required_record(connection, "snapshot", decision.snapshot_id)
        inputs = EventReplanInput.model_validate(snapshot["after_input"])
        if request.occurred_at < decision.as_of:
            raise HTTPException(422, "carrier_acceptance_precedes_decision")
        row = next((item for item in decision.plan.rows if item.lot == request.lot_id), None)
        if row is None:
            raise HTTPException(422, "carrier_lot_not_in_decision")
        shipment = next(item.shipment for item in inputs.manifest.demands if item.shipment.lot == request.lot_id)
        related = [item for item in ledger.executions(connection) if item["lot_id"] == request.lot_id]
        known_documents = {item["id"] for item in related}
        accepted_from_import = sum({
            item.act_id: item.kg for item in inputs.receipts
            if item.lot == request.lot_id and item.kind == "final" and item.node == shipment.point
            and item.act_id not in known_documents
        }.values())
        registered = [item for item in related if item["decision_id"] == request.decision_id]
        total = accepted_from_import + sum(item["accepted_kg"] for item in related)
        if (
            sum(item["accepted_kg"] for item in registered) + request.accepted_kg > row.delivered_kg
            or total + request.accepted_kg > shipment.mass_kg
        ):
            raise HTTPException(409, "carrier_acceptance_exceeds_lot")
        verify_execution_order(inputs, decision, request, registered)
        event = ReplayExecution(
            **request.model_dump(), id=identifier, actor=actor, received_at=datetime.now(timezone.utc),
        )
        ledger.append_record(connection, "execution", actor, event.model_dump(mode="json"), parent_id=decision.id, known_at=event.known_at)
        ledger.advance_workspace(connection)
    return event

import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated

from contracts.decision import UTC, Bundle, PaidExpense, Period
from contracts.event_replan import EventReplanInput
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import OperationalError

from arcticflow.api.decisions import Revision
from arcticflow.api.pilot import pilot_actor
from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.affected import is_published_reach
from arcticflow.monitoring.carrier_replay import (
    ALGORITHM_VERSION, SEASONAL_ALGORITHM, Job, BASE_OBSERVATION, DEMO_OBSERVATION, LABEL, POLICY_VERSION, SCENARIO_ID,
    ConfirmedCosts, DecisionRequest, Demo, ExecutionRequest, ManualSounding, Observation, Preview, ReplayDecision,
    ReplayExecution, ReplayObservation, ReplaySnapshot, Run, RunRequest, SnapshotRequest, SoundingReaches, StoredReplay,
    calculate_preview, replay_observation,
)
from arcticflow.monitoring.catalog import outcome_payload
from arcticflow.monitoring.commitments import mandatory_moves, occupied_intervals, reserve_moves, verify_unassigned_mass
from arcticflow.monitoring.execution_order import acceptance_limit, unaccepted_assignment, verify_operation, verify_stock
from arcticflow.monitoring.facts import lot_states, with_executions
from arcticflow.monitoring.resource_events import disruptions_at
from arcticflow.monitoring.planning_worker import work_once
from arcticflow.monitoring.scheduling import (
    enqueue_affected, freeze, job_status, load_source, prepare, public_snapshot, queue_run, required_record,
)
from arcticflow.monitoring.soundings import observations_at, preview_observations, reaches_at

router = APIRouter(prefix="/api/v1/carrier", tags=["carrier-replay"])
Actor = Annotated[str, Depends(pilot_actor)]


@contextmanager
def database(*, write=False):
    try:
        with (engine.begin() if write else engine.connect()) as connection:
            yield connection
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error


def require_new_observation(bundle: Bundle, observation: ReplayObservation) -> None:
    if observation.validity is not None:
        if not any(observation.segment == reach.segment for reach in reaches_at(bundle)):
            raise HTTPException(422, "carrier_event_wrong_corridor")
        return
    if observation.observed_at < BASE_OBSERVATION.known_at:
        raise HTTPException(422, "carrier_observation_precedes_replay")
    # Validate that the replay fixture can use this sounding before admitting it to the ledger.
    prepare(bundle, observation.known_at, observation, [])


@router.get("/sounding-reaches", response_model=SoundingReaches)
def sounding_reaches(scenario_id: str, as_of: UTC):
    with database() as connection:
        source = load_source(connection, scenario_id)
        return SoundingReaches(source_revision=source["digest"],
                               reaches=reaches_at(Bundle.model_validate(source["bundle"]), as_of))


@router.post("/preview", response_model=Preview)
def preview_observation(observation: ManualSounding | Observation, as_of: UTC | None = None,
                        reference: bool = False, scenario_id: str = SCENARIO_ID):
    cutoff = as_of or observation.known_at
    event = replay_observation(observation)
    visible = event if event.known_at <= cutoff else None
    with database() as connection:
        bundle = Bundle.model_validate(load_source(connection, scenario_id)["bundle"])
        executions = [] if reference else ledger.executions(connection, cutoff)
        locked = [] if reference else mandatory_moves(connection, bundle, cutoff, executions)
        reservations = {} if reference else occupied_intervals(connection, cutoff)
        history = () if reference else observations_at(connection, bundle, cutoff)
        outages = () if reference else disruptions_at(connection, bundle.id, cutoff)
    require_new_observation(bundle, event)
    earlier, later = preview_observations(history, visible)
    before, after = prepare(bundle, cutoff, visible, executions, locked_moves=locked, reservations=reservations,
                            earlier_observations=earlier, later_observations=later, disruptions=outages)
    return calculate_preview(before, after, visible)


@router.get("/demo", response_model=Demo)
def demo(first_hour_depth_cm: Annotated[float | None, Query(ge=0, le=1000, allow_inf_nan=False)] = None):
    # The published control exercise stays reproducible after private dispatch work.
    with database() as connection:
        bundle = Bundle.model_validate(load_source(connection)["bundle"])
    event = replay_observation(DEMO_OBSERVATION)
    before, after = prepare(bundle, event.known_at, event, [])
    if first_hour_depth_cm is not None:
        start = min(leg.start for trip in after.trips for leg in trip.path.legs
                    if leg.segment == event.segment and leg.operation == "sail")
        correction = ManualSounding(
            schema_version=2, segment=event.segment, validity=Period(start=start, end=start + timedelta(hours=1)),
            depth_cm=first_hour_depth_cm, observed_at=event.known_at, published_at=event.known_at,
            known_at=event.known_at, source_ref="Учебное уточнение на первый час прохода по участку",
        )
        original, event = event, replay_observation(correction)
        before, after = prepare(bundle, event.known_at, event, [], prior=original)
    preview = calculate_preview(before, after, event)
    return Demo(label=LABEL, as_of=preview.as_of, observation=DEMO_OBSERVATION, preview=preview)


@router.post("/events", response_model=ReplayObservation)
def register_observation(observation: ManualSounding | Observation, actor: Actor):
    event = replay_observation(observation, datetime.now(timezone.utc))
    submitted = observation.model_dump(mode="json")
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, "event", event.id)
        if existing is not None:
            if any(existing[key] != value for key, value in submitted.items()):
                raise HTTPException(409, "carrier_event_conflict")
            return existing
        if event.validity is None:
            require_new_observation(Bundle.model_validate(load_source(connection)["bundle"]), event)
        ledger.append_record(connection, "event", actor, event.model_dump(mode="json"), known_at=event.known_at)
        targets = enqueue_affected(connection, event.known_at, actor, segments={event.segment}, trigger_sounding=event.id)
        # A published reach can have a measured depth before any of its manifests becomes available.
        if not targets and (event.validity is None or not is_published_reach(connection, event.segment)):
            raise HTTPException(422, "carrier_event_wrong_corridor")
    return event


@router.post("/snapshots", response_model=ReplaySnapshot)
def create_snapshot(request: SnapshotRequest, actor: Actor):
    with database(write=True) as connection:
        return freeze(connection, request, actor)


@router.get("/snapshots/{identifier}", response_model=ReplaySnapshot)
def get_snapshot(identifier: str, actor: Actor):
    with database() as connection:
        return public_snapshot(required_record(connection, "snapshot", identifier))


@router.get("/snapshots/{identifier}/planning-run", response_model=StoredReplay)
def get_snapshot_run(identifier: str, actor: Actor, response: Response,
                     run_id: str | None = None, decision_id: str | None = None):
    with database() as connection:
        required_record(connection, "snapshot", identifier)
        expected_run = ledger.record_id("run", identifier)
        expected_decision = ledger.record_id("decision", expected_run)
        if (run_id and run_id != expected_run) or (decision_id and decision_id != expected_decision):
            raise HTTPException(409, "carrier_snapshot_run_mismatch")
        response.headers["Cache-Control"] = "no-store"
        return {
            "run": required_record(connection, "run", expected_run),
            "decision": required_record(connection, "decision", decision_id) if decision_id
            else ledger.read_record(connection, "decision", expected_decision),
        }


@router.post("/jobs", response_model=Job)
def submit_job(request: RunRequest, actor: Actor):
    with database(write=True) as connection:
        return queue_run(connection, request.snapshot_id, actor)


@router.post("/jobs/{identifier}/retry", response_model=Job)
def retry_job(identifier: str, actor: Actor):
    with database(write=True) as connection:
        jobs = ledger.jobs
        connection.execute(jobs.update().where(jobs.c.id == identifier, jobs.c.status == "failed").values(
            status="queued", lease_token=None, lease_until=None))
        return job_status(connection, identifier)


@router.get("/jobs/{identifier}", response_model=Job)
def read_job(identifier: str, actor: Actor):
    with database() as connection:
        return job_status(connection, identifier)


@router.post("/planning-runs", response_model=Run)
def create_run(request: RunRequest, actor: Actor):
    job = submit_job(request, actor)
    # Legacy clients wait for the same durable job, outside the write transaction.
    if engine.dialect.name == "sqlite" and job.status == "queued":
        work_once(engine, job.id)
    deadline = time.monotonic() + 30
    while True:
        with database() as connection:
            current = job_status(connection, job.id)
            if current.status == "succeeded":
                return required_record(connection, "run", job.id)
            if current.status == "failed":
                raise HTTPException(422, current.error)
        if time.monotonic() >= deadline:
            raise HTTPException(503, "carrier_job_pending", headers={"Retry-After": "1"})
        time.sleep(0.1)


@router.get("/planning-runs/{run_id}", response_model=Run)
def get_run(run_id: str, actor: Actor, response: Response):
    with database() as connection:
        response.headers["Cache-Control"] = "no-store"
        return required_record(connection, "run", run_id)


@router.get("/decisions/{identifier}", response_model=ReplayDecision)
def read_decision(identifier: str, actor: Actor):
    with database() as connection:
        return required_record(connection, "decision", identifier)


@router.get("/decisions/{identifier}/confirmed-costs", response_model=ConfirmedCosts)
def decision_confirmed_costs(identifier: str, actor: Actor, response: Response,
                             outcome_revision: Revision = None, as_of: UTC | None = None):
    with database() as connection:
        decision = ReplayDecision.model_validate(required_record(connection, "decision", identifier))
        records = outcome_payload(connection, decision.scenario_id, outcome_revision)
    if records is None:
        raise HTTPException(404, "evaluation_revision_unavailable")
    documents = {}
    for row in records:
        if row["kind"] != "paid_expense" or row["decision_id"] != decision.id:
            continue
        document = PaidExpense.model_validate(row)
        if as_of is None or document.known_at <= as_of:
            documents[document.document_id] = document
    response.headers["Cache-Control"] = "no-store"
    return ConfirmedCosts(
        decision_id=decision.id, outcome_revision=outcome_revision or ledger.digest(records), as_of=as_of,
        confirmed_cost_rub=sum(doc.amount_rub for doc in documents.values()) if documents else None,
        documents=list(documents.values()),
    )


@router.get("/decisions/{identifier}/executions", response_model=list[ReplayExecution])
def decision_executions(identifier: str, actor: Actor, as_of: UTC | None = None):
    with database() as connection:
        required_record(connection, "decision", identifier)
        return [r for r in ledger.executions(connection, as_of) if r["decision_id"] == identifier]


@router.get("/decisions/{identifier}/acceptance-limit", response_model=int)
def read_acceptance_limit(identifier: str, lot_id: str, as_of: UTC, occurred_at: UTC, actor: Actor, response: Response,
                          known_at: UTC | None = None):
    with database() as connection:
        decision = ReplayDecision.model_validate(required_record(connection, "decision", identifier))
        snap = required_record(connection, "snapshot", decision.snapshot_id)
        inputs = EventReplanInput.model_validate(snap["after_input"])
        bundle = Bundle.model_validate(load_source(connection, decision.scenario_id)["bundle"])
        rows = [r for r in ledger.executions(connection, as_of)
                if r.get("scenario_id", SCENARIO_ID) == decision.scenario_id and r["lot_id"] == lot_id]
        response.headers["Cache-Control"] = "no-store"
        return acceptance_limit(inputs, decision, bundle, rows, lot_id, as_of, occurred_at, known_at)


@router.post("/decisions", response_model=ReplayDecision)
def register_decision(request: DecisionRequest, actor: Actor):
    identifier = ledger.record_id("decision", request.planning_run_id)
    submitted = request.model_dump(mode="json")
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, "decision", identifier)
        if existing is not None:
            if any(existing[key] != value for key, value in submitted.items()):
                raise HTTPException(409, "carrier_decision_conflict")
            return existing
        run = Run.model_validate(required_record(connection, "run", request.planning_run_id))
        snapshot = required_record(connection, "snapshot", run.snapshot_id)
        source = load_source(connection, snapshot["scenario_id"], lock=True)
        bundle = Bundle.model_validate(source["bundle"])
        observations = observations_at(connection, bundle, run.preview.as_of)
        event = observations[-1] if observations else None
        newest_event_id = event.id if event else None
        if (
            snapshot["policy_version"] != POLICY_VERSION
            or snapshot.get("versions", {}).get("algorithm") not in {ALGORITHM_VERSION, SEASONAL_ALGORITHM}
            or snapshot["event_id"] != newest_event_id
        ):
            raise HTTPException(409, "carrier_snapshot_stale")
        executions = ledger.executions(connection, run.preview.as_of)
        current_locks = mandatory_moves(connection, bundle, run.preview.as_of, executions)
        # Rebuild only the dated inputs; the exact search already ran in the worker.
        _, checked = prepare(bundle, run.preview.as_of, event, executions, locked_moves=current_locks,
                             reservations=occupied_intervals(connection, run.preview.as_of),
                             earlier_observations=observations[:-1],
                             disruptions=disruptions_at(connection, bundle.id, run.preview.as_of))
        if checked.revision != snapshot["after_input"]["revision"]:
            raise HTTPException(409, "carrier_snapshot_stale")
        result = run.preview.after
        plan = next((candidate for candidate in [result.baseline, *result.plans] if candidate.strategy == request.strategy), None)
        if (plan is None or not plan.moves) and current_locks:
            raise HTTPException(409, "carrier_manifest_already_assigned")
        if plan is None or not plan.moves:
            raise HTTPException(422, "carrier_strategy_unavailable")
        verify_unassigned_mass(connection, plan, checked, bundle)
        decision = ReplayDecision(
            **request.model_dump(), id=identifier, snapshot_id=run.snapshot_id, actor=actor,
            scenario_id=snapshot["scenario_id"], as_of=run.preview.as_of, decided_at=datetime.now(timezone.utc), plan=plan,
        )
        ledger.append_record(connection, "decision", actor, decision.model_dump(mode="json"), parent_id=run.id)
        reserve_moves(connection, decision, checked)
        ledger.advance_workspace(connection)
        resources = {r.resource_id for move in plan.moves for r in move.reservations} | {m.resource_id for m in plan.moves}
        enqueue_affected(connection, decision.as_of, actor, owner=bundle.id, resources=resources)
    return decision


@router.post("/execution-events", response_model=ReplayExecution)
def register_execution(request: ExecutionRequest, actor: Actor):
    identity = {"lot_id": request.lot_id, "source_ref": request.source_ref}
    submitted = request.model_dump(mode="json")
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        decision = ReplayDecision.model_validate(required_record(connection, "decision", request.decision_id))
        identifier = ledger.record_id("execution", {**identity, "scenario_id": decision.scenario_id, "kind": request.kind})
        existing = ledger.read_record(connection, "execution", identifier)
        if existing is None:
            legacy = ledger.read_record(connection, "execution", ledger.record_id("execution", identity))
            if legacy and legacy.get("scenario_id", SCENARIO_ID) == decision.scenario_id and legacy.get("kind", "final") == request.kind:
                existing = legacy
        if existing is not None:
            previous = ExecutionRequest.model_validate({k: existing[k] for k in ExecutionRequest.model_fields if k in existing})
            same = previous.model_dump(mode="json")
            if request.node is None and existing.get("kind", "final") == "final":
                same["node"] = None
            if request.use_registration_clock:
                submitted["known_at"] = same["known_at"]
            if same != submitted:
                raise HTTPException(409, "carrier_execution_conflict")
            return existing
        snapshot = required_record(connection, "snapshot", decision.snapshot_id)
        inputs = EventReplanInput.model_validate(snapshot["after_input"])
        received_at = datetime.now(timezone.utc)
        if request.use_registration_clock:
            if request.published_at > received_at:
                raise HTTPException(422, "Время публикации акта ещё не наступило")
            request = request.model_copy(update={"known_at": received_at})
        if request.occurred_at < decision.as_of:
            raise HTTPException(422, "carrier_acceptance_precedes_decision")
        row = next((item for item in decision.plan.rows if item.lot == request.lot_id), None)
        if row is None:
            raise HTTPException(422, "carrier_lot_not_in_decision")
        shipment = next(item.shipment for item in inputs.manifest.demands if item.shipment.lot == request.lot_id)
        related = [item for item in ledger.executions(connection) if item["lot_id"] == request.lot_id
                   and item.get("scenario_id", SCENARIO_ID) == decision.scenario_id]
        bundle = Bundle.model_validate(load_source(connection, decision.scenario_id, lock=True)["bundle"])
        lot_docs = [r for r in bundle.receipts if (r.lot, r.point, r.cargo) == (shipment.lot, shipment.point, shipment.cargo)]
        if any(r.act_id == request.source_ref and r.kind == request.kind for r in lot_docs):
            raise HTTPException(409, "carrier_document_already_imported")
        registered = [item for item in related if item["decision_id"] == request.decision_id]
        if request.kind == "final":
            # A backdated write must respect every already signed document.
            end = datetime.max.replace(tzinfo=timezone.utc)
            state = with_executions(bundle, related, end)
            balance = next((r for r in lot_states(state, end) if r.lot_id == shipment.lot), None)
            if balance is None:
                raise HTTPException(409, "carrier_lot_unavailable_in_release")
            if request.accepted_kg > min(balance.remaining_kg, unaccepted_assignment(decision, shipment.lot, registered)):
                raise HTTPException(409, "carrier_acceptance_exceeds_lot")
        node, allocations, debits, path_debits = verify_operation(inputs, decision, request, registered, shipment)
        event = ReplayExecution(
            **request.model_dump(exclude={"node"}), node=node, origin_node=next(iter(debits)) if len(debits) == 1 else None,
            path_allocations_kg=allocations, debits_kg=debits, path_debits_kg=path_debits, scenario_id=decision.scenario_id,
            id=identifier, actor=actor, point=shipment.point, cargo=shipment.cargo, received_at=received_at,
            availability_basis="server_receipt" if request.use_registration_clock else "replay_clock",
        )
        verify_stock(bundle, related, event.model_dump(mode="json"))
        ledger.append_record(connection, "execution", actor, event.model_dump(mode="json"), parent_id=decision.id, known_at=event.known_at)
        ledger.advance_workspace(connection)
        moves = [m for m in decision.plan.moves if any(a.lot == shipment.lot for a in m.assignments)]
        resources = {r.resource_id for m in moves for r in m.reservations} | {m.resource_id for m in moves}
        enqueue_affected(connection, event.known_at, actor, owner=decision.scenario_id, resources=resources)
    return event

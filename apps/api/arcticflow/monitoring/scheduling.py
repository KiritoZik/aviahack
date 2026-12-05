"""Freeze decision inputs and schedule the same durable job for API and import events."""
from datetime import datetime, timezone

from contracts.decision import Bundle
from fastapi import HTTPException
from sqlalchemy import select

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.affected import affected_manifests
from arcticflow.monitoring.carrier_replay import (
    ALGORITHM_VERSION, POLICY_VERSION, SCENARIO_ID, Job, ReplayObservation, ReplaySnapshot, SnapshotRequest, input_pair,
)
from arcticflow.monitoring.catalog import active_revisions, release_query
from arcticflow.monitoring.commitments import mandatory_moves, occupied_intervals
from arcticflow.monitoring.facts import with_executions
from arcticflow.monitoring.release_view import current_soundings
from arcticflow.monitoring.resource_events import disruptions_at
from arcticflow.monitoring.soundings import before_sounding, observations_at, reaches_at

def load_source(connection, scenario_id=SCENARIO_ID, *, lock=False):
    query = release_query(scenario_id, None)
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
    prior: ReplayObservation | None = None, locked_moves=None, reservations=None, *,
    earlier_observations=(), later_observations=(), seasonal_edition=None, disruptions=(),
):
    try:
        return input_pair(bundle, as_of, event, executions, prior, locked_moves, reservations,
                          earlier_observations=earlier_observations, later_observations=later_observations,
                          disruptions=disruptions, seasonal_edition=seasonal_edition)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


def public_snapshot(record):
    return ReplaySnapshot.model_validate({k: v for k, v in record.items() if k in ReplaySnapshot.model_fields})


def freeze(connection, request, actor, *, trigger_sounding=None):
    resource_revision = ledger.lock_workspace(connection)
    source = load_source(connection, request.scenario_id)
    bundle = Bundle.model_validate(source["bundle"])
    if (request.point and request.point not in bundle.points) or (request.cargo and request.cargo not in bundle.cargos):
        raise HTTPException(422, "carrier_unknown_slice")
    observations = observations_at(connection, bundle, request.as_of)
    event = observations[-1] if observations else None
    if request.event_id:
        requested = ReplayObservation.model_validate(required_record(connection, "event", request.event_id))
        if not any(requested.segment == reach.segment for reach in reaches_at(bundle, request.as_of)):
            raise HTTPException(422, "carrier_event_wrong_corridor")
        if any(requested.id == item.id for item in observations):
            event = requested
    earlier = before_sounding(observations, event.id) if event else ()
    prior = earlier[-1] if earlier else None

    executions = ledger.executions(connection, request.as_of)
    locked = mandatory_moves(connection, bundle, request.as_of, executions)
    edition = None
    if bundle.carrier_template:
        from arcticflow.monitoring.seasonal import evidence_at
        edition = evidence_at(request.as_of)
    before, after = prepare(
        bundle, request.as_of, event, executions, prior, locked, occupied_intervals(connection, request.as_of),
        earlier_observations=earlier[:-1], seasonal_edition=edition,
        disruptions=disruptions_at(connection, bundle.id, request.as_of),
    )
    if not any((not request.point or request.point == d.shipment.point) and
               (not request.cargo or request.cargo == d.shipment.cargo) for d in after.manifest.demands):
        raise HTTPException(422, "carrier_no_manifest_for_selection")
    soundings = [e.model_dump(mode="json") for e in current_soundings(connection, bundle, request.as_of)]
    # A shared resource can require a new proposal even if this manifest has no leg on the measured reach.
    trigger = {"sounding_trigger": trigger_sounding} if trigger_sounding and not any(
        item.id == trigger_sounding for item in observations
    ) else {}
    if edition is not None:
        sections = {leg.section_id for trip in after.trips for leg in trip.path.legs}
        edition = {**edition, "records": [row for row in edition["records"] if row["section_id"] in sections]}
        trigger["seasonal_edition"] = ledger.digest(edition)
    algorithm = after.versions.get("algorithm", ALGORITHM_VERSION)
    revision = ledger.digest({
        **trigger, "monitoring_soundings": soundings,
        "source": source["digest"], "policy": POLICY_VERSION,
        "scenario": bundle.id, "point": request.point, "cargo": request.cargo,
        "algorithm": algorithm, "before": before.revision, "after": after.revision,
    })
    snapshot = ReplaySnapshot(
        id=ledger.record_id("snapshot", revision), scenario_id=bundle.id, point=request.point, cargo=request.cargo, event_id=event.id if event else None,
        prior_event_id=prior.id if prior else None,
        as_of=request.as_of, revision=revision, source_revision=source["digest"],
        versions={**after.versions, **trigger, "source": source["digest"], "forecast": ledger.digest([s.model_dump(mode="json") for s in after.scenarios]),
                  "rates": ledger.digest([after.shortfall_rates, [(t.path.rate_rub_kg, t.fixed_cost_rub) for t in after.trips]]),
                  "policy": POLICY_VERSION, "algorithm": algorithm},
        policy_version=POLICY_VERSION, resource_revision=resource_revision,
    )
    existing = ledger.read_record(connection, "snapshot", snapshot.id)
    if existing is not None:
        return public_snapshot(existing)
    ledger.append_record(connection, "snapshot", actor, {
        **snapshot.model_dump(mode="json"),
        "monitoring_soundings": soundings,
        "monitoring_receipts": [r.model_dump(mode="json") for r in with_executions(bundle, executions, request.as_of).receipts],
        "before_input": before.model_dump(mode="json"),
        "after_input": after.model_dump(mode="json"),
        "event": event.model_dump(mode="json") if event else None,
        **({"seasonal_edition": edition} if edition is not None else {}),
    }, parent_id=snapshot.event_id)
    return snapshot


def enqueue_affected(connection, cutoff, actor, *, trigger_sounding=None, **changes):
    targets = affected_manifests(connection, cutoff, sounding=trigger_sounding is not None, **changes)
    for scenario_id in targets:
        snapshot = freeze(connection, SnapshotRequest(scenario_id=scenario_id, as_of=cutoff), actor,
                          trigger_sounding=trigger_sounding)
        queue_run(connection, snapshot.id, actor)
    return targets


def queue_run(connection, snapshot_id, actor):
    snapshot = required_record(connection, "snapshot", snapshot_id)
    identifier = ledger.record_id("run", snapshot_id)
    completed = ledger.read_record(connection, "run", identifier)
    if completed:
        return job_status(connection, identifier)
    if snapshot["policy_version"] != POLICY_VERSION:
        raise HTTPException(409, "carrier_policy_changed")
    insert = ledger.postgres_insert if connection.dialect.name == "postgresql" else ledger.sqlite_insert
    connection.execute(insert(ledger.jobs).values(id=identifier, snapshot_id=snapshot_id, actor=actor,
        created_at=datetime.now(timezone.utc), status="queued").on_conflict_do_nothing(index_elements=["id"]))
    return job_status(connection, identifier)


def job_status(connection, identifier):
    j = ledger.jobs.c
    row = connection.execute(select(j.id, j.snapshot_id, j.status, j.error).where(j.id == identifier)).mappings().one_or_none()
    if row:
        return Job.model_validate(row)
    old = required_record(connection, "run", identifier)
    return Job(id=identifier, snapshot_id=old["snapshot_id"], status="succeeded")

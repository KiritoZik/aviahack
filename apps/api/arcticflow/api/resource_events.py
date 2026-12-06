"""Register outages for resources in the selected seasonal carrier manifest."""

from datetime import datetime, timezone
from typing import Annotated, Literal

from contracts.decision import UTC, Bundle, Period, Record
from contracts.event_replan import EventReplanInput
from fastapi import APIRouter, HTTPException, Response
from logistics.routing.event_replan_fixture import CarrierCaseUnavailable, prepare_carrier_case
from pydantic import StringConstraints, model_validator

from arcticflow.api.carrier import Actor, database
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import PREVIOUS_SEASONAL_ALGORITHM, SEASONAL_ALGORITHM, SnapshotRequest
from arcticflow.monitoring.resource_events import STAGE, resource_events_at
from arcticflow.monitoring.scheduling import freeze, load_source, public_snapshot, queue_run, required_record

router = APIRouter(prefix="/api/v1/carrier", tags=["carrier-replay"])
Reference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class ResourceEventRequest(Record):
    scenario_id: Reference
    resource_id: Reference
    validity: Period
    source_ref: Reference
    use_registration_clock: bool = True
    known_at: UTC | None = None

    @model_validator(mode="after")
    def availability(self):
        if not self.use_registration_clock and self.known_at is None:
            raise ValueError("Для учебной записи укажите время доступности документа")
        return self


class ResourceEvent(Record):
    id: str
    scenario_id: str
    resource_id: str
    validity: Period
    source_ref: str
    known_at: UTC
    received_at: UTC
    use_registration_clock: bool
    availability_basis: Literal["server_receipt", "replay_clock"]


class ResourceChoice(Record):
    id: str
    carrier: str
    available: Period


class ResourceEventJournal(Record):
    scenario_id: str
    as_of: UTC
    resources: list[ResourceChoice]
    events: list[ResourceEvent]


def seasonal_case(connection, scenario_id):
    bundle = Bundle.model_validate(load_source(connection, scenario_id)["bundle"])
    try:
        case = prepare_carrier_case(bundle)
    except CarrierCaseUnavailable as error:
        raise HTTPException(422, "Выберите сезонный манифест") from error
    if case.versions.get("algorithm") != SEASONAL_ALGORITHM:
        raise HTTPException(422, "Отказы ресурсов доступны для сезонных манифестов")
    return case


@router.get("/resource-events", response_model=ResourceEventJournal)
def list_resource_events(scenario_id: str, as_of: UTC, actor: Actor, response: Response,
                         snapshot_id: str | None = None):
    with database() as connection:
        if snapshot_id:
            record = required_record(connection, "snapshot", snapshot_id)
            snapshot = public_snapshot(record)
            if snapshot.scenario_id != scenario_id or snapshot.as_of != as_of:
                raise HTTPException(409, "carrier_snapshot_run_mismatch")
            if snapshot.versions.get("algorithm") not in {PREVIOUS_SEASONAL_ALGORITHM, SEASONAL_ALGORITHM}:
                raise HTTPException(422, "Отказы ресурсов доступны для сезонных манифестов")
            inputs = EventReplanInput.model_validate(record["after_input"])
            pinned = {event.event_id for event in inputs.disruptions}
            fleet = inputs.fleet
        else:
            pinned = None
            fleet = seasonal_case(connection, scenario_id).fleet
        events = resource_events_at(connection, scenario_id, as_of)
    response.headers["Cache-Control"] = "no-store"
    return ResourceEventJournal(
        scenario_id=scenario_id, as_of=as_of, events=[
            ResourceEvent.model_validate(row) for row in events if pinned is None or row["id"] in pinned
        ],
        resources=[ResourceChoice(id=r.id, carrier=r.carrier, available=r.available) for r in fleet],
    )


@router.post("/resource-events", response_model=ResourceEvent)
def register_resource_event(request: ResourceEventRequest, actor: Actor):
    identifier = ledger.record_id(STAGE, [request.scenario_id, request.resource_id, request.source_ref])
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        existing = ledger.read_record(connection, STAGE, identifier)
        if existing:
            saved = ResourceEvent.model_validate(existing)
            if (saved.validity != request.validity or saved.use_registration_clock != request.use_registration_clock
                    or (not request.use_registration_clock and saved.known_at != request.known_at)):
                raise HTTPException(409, "carrier_resource_event_conflict")
            return saved
        case = seasonal_case(connection, request.scenario_id)
        if not any(resource.id == request.resource_id for resource in case.fleet):
            raise HTTPException(422, "Ресурс отсутствует в выбранном сезонном манифесте")
        received = datetime.now(timezone.utc)
        event = ResourceEvent(
            id=identifier, scenario_id=request.scenario_id, resource_id=request.resource_id,
            validity=request.validity, source_ref=request.source_ref,
            received_at=received, use_registration_clock=request.use_registration_clock,
            known_at=received if request.use_registration_clock else request.known_at,
            availability_basis="server_receipt" if request.use_registration_clock else "replay_clock",
        )
        ledger.append_record(connection, STAGE, actor, event.model_dump(mode="json"), known_at=event.known_at)
        cutoff = max(event.known_at, case.manifest.known_at)
        snapshot = freeze(connection, SnapshotRequest(scenario_id=request.scenario_id, as_of=cutoff), actor)
        queue_run(connection, snapshot.id, actor)
    return event

from datetime import datetime
from uuid import uuid4

from contracts.decision import UTC, Bundle, Record
from contracts.seasonal import SeasonalEdition
from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from arcticflow.api.carrier import Actor, database
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring import catalog
from arcticflow.monitoring.carrier_replay import Preview, SEASONAL_ALGORITHM, calculate_preview
from arcticflow.monitoring.commitments import mandatory_moves, occupied_intervals
from arcticflow.monitoring.resource_events import disruptions_at
from arcticflow.monitoring.scheduling import load_source, prepare, required_record
from arcticflow.monitoring.seasonal import evidence_at
from arcticflow.monitoring.seed import activate, store_revision
from arcticflow.monitoring.soundings import observations_at

router = APIRouter(prefix="/api/v1", tags=["seasonal"])


class DemoCopy(Record):
    scenario_id: str


@router.get("/seasonal-evidence", response_model=SeasonalEdition, response_model_exclude_unset=True)
def seasonal_evidence(as_of: UTC):
    return evidence_at(as_of)


@router.get("/carrier/snapshots/{identifier}/seasonal-evidence", response_model=SeasonalEdition, response_model_exclude_unset=True)
def snapshot_evidence(identifier: str, as_of: UTC, actor: Actor):
    with database() as connection:
        snapshot = required_record(connection, "snapshot", identifier)
    if datetime.fromisoformat(snapshot["as_of"]) != as_of:
        raise HTTPException(409, "Срез выпуска не совпадает с временем сохранённого решения")
    if "seasonal_edition" not in snapshot:
        raise HTTPException(404, "Для этого снимка подробный сезонный выпуск не был сохранён")
    return snapshot["seasonal_edition"]


@router.get("/carrier/seasonal-preview", response_model=Preview)
def seasonal_preview(scenario_id: str, as_of: UTC):
    with database() as connection:
        bundle = Bundle.model_validate(load_source(connection, scenario_id)["bundle"])
        if not bundle.carrier_template:
            raise HTTPException(422, "Выберите сезонный манифест")
        acts = ledger.executions(connection, as_of)
        locked = mandatory_moves(connection, bundle, as_of, acts)
        holds = occupied_intervals(connection, as_of)
        soundings = observations_at(connection, bundle, as_of)
        outages = disruptions_at(connection, bundle.id, as_of)
    latest = soundings[-1] if soundings else None
    before, after = prepare(bundle, as_of, latest, acts, locked_moves=locked, reservations=holds,
                            earlier_observations=soundings[:-1], disruptions=outages)
    return calculate_preview(before, after, latest, algorithm=SEASONAL_ALGORITHM)


def isolated_resources(bundle, suffix):
    """Use the same physical parameters on distinct training vehicles."""
    names = {r.id: f"{r.id}-{suffix}" for r in bundle.resources}
    for resource in bundle.resources:
        resource.id = names[resource.id]
        resource.requires = [names[rid] for rid in resource.requires]
    for shipment in [bundle.shipment, *(item.shipment for item in bundle.companion_demands)]:
        for path in [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]:
            for leg in path.legs:
                leg.resources = [names[rid] for rid in leg.resources]


@router.post("/carrier/demo-copies", response_model=DemoCopy)
def create_demo_copy(request: DemoCopy, actor: Actor):
    with database(write=True) as connection:
        ledger.lock_workspace(connection)
        source = load_source(connection, request.scenario_id)
        bundle = Bundle.model_validate(source["bundle"])
        if not bundle.carrier_template or "-copy-" in bundle.id:
            raise HTTPException(422, "Выберите исходный сезонный сценарий для нового показа")
        template = connection.execute(select(catalog.scenarios).where(
            catalog.scenarios.c.id == bundle.id)).mappings().one()
        suffix = uuid4().hex[:12]
        bundle.id += f"-copy-{suffix}"
        isolated_resources(bundle, suffix)
        payload = bundle.model_dump(mode="json")
        scenario = dict(template, id=bundle.id, label=f'{template["label"]} · показ {suffix[:6]}')
        insert = ledger.postgres_insert if connection.dialect.name == "postgresql" else ledger.sqlite_insert
        connection.execute(catalog.scenarios.insert().values(**scenario))
        connection.execute(catalog.bundles.insert().values(id=bundle.id, payload=payload))
        connection.execute(catalog.releases.insert().values(id=bundle.id))
        later = catalog.outcome_payload(connection, request.scenario_id, None) or []
        digest = ledger.digest(later)
        connection.execute(catalog.outcomes.insert().values(id=bundle.id, payload=later, revision=digest))
        connection.execute(catalog.outcome_revisions.insert().values(scenario_id=bundle.id, digest=digest, payload=later))
        revision = store_revision(connection, insert, bundle.id, {"scenario": scenario, "bundle": payload, "outcomes": later})
        activate(connection, insert, bundle.id, revision)
    return DemoCopy(scenario_id=bundle.id)

from contracts.decision import UTC, Bundle
from fastapi import APIRouter, HTTPException

from arcticflow.api.decisions import Revision
from arcticflow.db import engine
from arcticflow.monitoring.release_view import release_view
from arcticflow.monitoring.diagnostics import Diagnostics, diagnose

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")


@router.get("/diagnostics", response_model=Diagnostics)
def get_diagnostics(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None, snapshot_id: str | None = None):
    with engine.connect() as connection:
        bundle, _, _ = release_view(connection, scenario_id, as_of, revision, snapshot_id, point, cargo)
    if point not in bundle.points or cargo not in bundle.cargos:
        raise HTTPException(422, "Срез или фильтр недоступен")
    report = diagnose(bundle, as_of, point, cargo)
    if bundle.allocation and bundle.allocation.known_at <= as_of:
        report.manifest_known_at = bundle.allocation.known_at
    return report

from contracts.decision import UTC, Bundle
from fastapi import APIRouter, HTTPException

from arcticflow.api.decisions import Revision, load_release
from arcticflow.monitoring.diagnostics import Diagnostics, diagnose

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")


@router.get("/diagnostics", response_model=Diagnostics)
def get_diagnostics(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None):
    row = load_release(scenario_id, revision, with_outcomes=False)
    bundle = Bundle.model_validate(row["bundle"])
    if point not in bundle.points or cargo not in bundle.cargos:
        raise HTTPException(422, "Срез или фильтр недоступен")
    return diagnose(bundle, as_of, point, cargo)

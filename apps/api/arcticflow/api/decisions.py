from typing import Annotated

from contracts.decision import (
    UTC,
    Bundle,
    Evaluation,
    Evidence,
    Snapshot,
    StationLevelForecast,
)
from fastapi import APIRouter, HTTPException, Query
from forecast.stations import station_level_forecast
from logistics.evaluation.replay import compare
from sqlalchemy.exc import OperationalError

from arcticflow.db import engine
from arcticflow.monitoring.catalog import release_query
from arcticflow.monitoring.snapshot import snapshot

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")
Revision = Annotated[str | None, Query(pattern=r"^[a-f0-9]{64}$")]


def load_release(scenario_id: str, revision: str | None, *, with_outcomes: bool):
    query = release_query(scenario_id, revision, include_outcomes=with_outcomes)
    try:
        with engine.connect() as conn:
            row = conn.execute(query).mappings().one_or_none()
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error
    if row is None:
        raise HTTPException(404, "scenario_data_unavailable")
    return row


def build_view(bundle, as_of, point, cargo, revision):
    try:
        return snapshot(bundle, as_of, point, cargo, revision=revision)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/snapshot", response_model=Snapshot)
def get_snapshot(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None):
    row = load_release(scenario_id, revision, with_outcomes=False)
    bundle = Bundle.model_validate(row["bundle"])
    return build_view(bundle, as_of, point, cargo, row["digest"])


@router.get("/evaluation", response_model=Evaluation)
def get_evaluation(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None):
    row = load_release(scenario_id, revision, with_outcomes=True)
    bundle = Bundle.model_validate(row["bundle"])
    view = build_view(bundle, as_of, point, cargo, row["digest"])
    later = [Evidence.model_validate(record) for record in row["outcomes"]]
    return compare(view, later, bundle)


@router.get("/station-forecast", response_model=StationLevelForecast)
def get_station_forecast(scenario_id: str, as_of: UTC, point: str, revision: Revision = None):
    row = load_release(scenario_id, revision, with_outcomes=False)
    bundle = Bundle.model_validate(row["bundle"])
    try:
        return station_level_forecast(bundle, as_of, point, row["digest"])
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

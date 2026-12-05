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
from arcticflow.monitoring.catalog import outcome_payload, release_query
from arcticflow.monitoring.snapshot import snapshot
from arcticflow.monitoring.release_view import release_view
from arcticflow.monitoring.carrier_ledger import digest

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


def live_view(connection, scenario_id, as_of, point, cargo, revision, snapshot_id):
    bundle, revision, suffix = release_view(connection, scenario_id, as_of, revision, snapshot_id, point, cargo)
    view = build_view(bundle, as_of, point, cargo, revision)
    if suffix:
        view.snapshot_id = snapshot_id or f"{view.snapshot_id}/{suffix}"
    return bundle, view


@router.get("/snapshot", response_model=Snapshot)
def get_snapshot(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None, snapshot_id: str | None = None):
    with engine.connect() as connection:
        return live_view(connection, scenario_id, as_of, point, cargo, revision, snapshot_id)[1]


@router.get("/evaluation", response_model=Evaluation)
def get_evaluation(scenario_id: str, as_of: UTC, point: str, cargo: str, revision: Revision = None,
                   snapshot_id: str | None = None, outcome_revision: Revision = None):
    with engine.connect() as connection:
        bundle, view = live_view(connection, scenario_id, as_of, point, cargo, revision, snapshot_id)
        later = outcome_payload(connection, scenario_id, outcome_revision)
        if later is None:
            raise HTTPException(404, "evaluation_revision_unavailable")
    evidence = [Evidence.model_validate(record) for record in later if record["kind"] != "paid_expense"]
    result = compare(view, evidence, bundle)
    result.outcome_revision = outcome_revision or digest(later)
    return result


@router.get("/station-forecast", response_model=StationLevelForecast)
def get_station_forecast(scenario_id: str, as_of: UTC, point: str, revision: Revision = None):
    row = load_release(scenario_id, revision, with_outcomes=False)
    bundle = Bundle.model_validate(row["bundle"])
    try:
        return station_level_forecast(bundle, as_of, point, row["digest"])
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

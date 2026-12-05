from typing import Annotated

from contracts.decision import UTC, Bundle, Evaluation, Evidence, Snapshot
from fastapi import APIRouter, Depends, HTTPException
from logistics.evaluation.replay import compare
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from arcticflow.db import engine
from arcticflow.monitoring.catalog import bundles, outcomes, releases
from arcticflow.monitoring.snapshot import snapshot

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")


def load_payload(table, scenario_id):
    try:
        with engine.connect() as conn:
            data = conn.scalar(
                select(table.c.payload)
                .join(releases, table.c.id == releases.c.id)
                .where(table.c.id == scenario_id)
            )
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error
    if data is None:
        raise HTTPException(404, "scenario_data_unavailable")
    return data


def get_bundle(scenario_id: str) -> Bundle:
    return Bundle.model_validate(load_payload(bundles, scenario_id))


def get_outcomes(scenario_id: str) -> list[Evidence]:
    return [Evidence.model_validate(row) for row in load_payload(outcomes, scenario_id)]


@router.get("/snapshot", response_model=Snapshot)
def get_snapshot(
    as_of: UTC, point: str, cargo: str, bundle: Annotated[Bundle, Depends(get_bundle)]
):
    try:
        return snapshot(bundle, as_of, point, cargo)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/evaluation", response_model=Evaluation)
def get_evaluation(
    view: Annotated[Snapshot, Depends(get_snapshot)],
    later: Annotated[list[Evidence], Depends(get_outcomes)],
):
    return compare(view, later)

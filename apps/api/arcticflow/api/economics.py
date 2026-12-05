from typing import Annotated

from fastapi import APIRouter, Query
from logistics.evaluation.economics import Economics, Stage, project

router = APIRouter(prefix="/api/v1/pilot", tags=["pilot"])


@router.get("/economics", response_model=Economics)
def economics(stage: Stage = "pilot", cohort_t: Annotated[int | None, Query(ge=1, le=1_000_000)] = None):
    default_mass = 200 if stage == "pilot" else 2_000
    return project(stage, default_mass if cohort_t is None else cohort_t)

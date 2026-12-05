from typing import Literal

from contracts.scenario import Scenario
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from arcticflow.api.decisions import router
from arcticflow.db import engine
from arcticflow.monitoring.catalog import releases, scenarios

app = FastAPI(
    title="ArcticFlow",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
    swagger_ui_oauth2_redirect_url=None,
)


app.include_router(router)


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/api/v1/health", response_model=Health)
def health() -> Health:
    try:
        with engine.connect() as connection:
            connection.execute(select(releases.c.id).limit(1))
    except OperationalError as error:
        raise HTTPException(status_code=503, detail="database_unavailable") from error
    return Health()


@app.get("/api/v1/scenarios", response_model=list[Scenario])
def list_scenarios() -> list[Scenario]:
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                select(scenarios).join(releases, scenarios.c.id == releases.c.id).order_by(scenarios.c.id)
            ).mappings()
            return [Scenario.model_validate(row) for row in rows]
    except OperationalError as error:
        raise HTTPException(status_code=503, detail="database_unavailable") from error

from typing import Literal

from contracts.scenario import PublishedScenario
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from sqlalchemy import and_, select
from sqlalchemy.exc import OperationalError

from arcticflow.api.carrier import router as carrier_router
from arcticflow.api.decision_export import router as decision_export_router
from arcticflow.api.decisions import router
from arcticflow.api.diagnostics import router as diagnostics_router
from arcticflow.api.economics import router as economics_router
from arcticflow.api.hydrometeo import router as hydrometeo_router
from arcticflow.api.pilot import router as pilot_router
from arcticflow.api.resource_events import router as resource_events_router
from arcticflow.api.seasonal import router as seasonal_router
from arcticflow.api.water_quality import router as water_quality_router
from arcticflow.db import engine
from arcticflow.monitoring.catalog import active_revisions, revisions, scenarios

app = FastAPI(
    title="Северный Альянс",
    version="0.1.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    redoc_url=None,
    swagger_ui_oauth2_redirect_url=None,
)


app.include_router(router)
app.include_router(carrier_router)
app.include_router(decision_export_router)
app.include_router(diagnostics_router)
app.include_router(economics_router)
app.include_router(hydrometeo_router)
app.include_router(pilot_router)
app.include_router(water_quality_router)
app.include_router(seasonal_router)
app.include_router(resource_events_router)


class Health(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/api/v1/health", response_model=Health)
def health() -> Health:
    try:
        with engine.connect() as connection:
            connection.execute(select(active_revisions.c.scenario_id).limit(1))
    except OperationalError as error:
        raise HTTPException(status_code=503, detail="database_unavailable") from error
    return Health()


@app.get("/api/v1/scenarios", response_model=list[PublishedScenario])
def list_scenarios() -> list[PublishedScenario]:
    try:
        with engine.connect() as connection:
            rows = connection.execute(
                select(
                    scenarios,
                    revisions.c.bundle["shipment"]["point"].as_string().label("default_point"),
                    revisions.c.bundle["shipment"]["cargo"].as_string().label("default_cargo"),
                )
                .join(active_revisions, scenarios.c.id == active_revisions.c.scenario_id)
                .join(revisions, and_(
                    revisions.c.scenario_id == active_revisions.c.scenario_id,
                    revisions.c.digest == active_revisions.c.digest,
                ))
                .order_by(scenarios.c.id)
            ).mappings()
            return [PublishedScenario.model_validate(row) for row in rows]
    except OperationalError as error:
        raise HTTPException(status_code=503, detail="database_unavailable") from error

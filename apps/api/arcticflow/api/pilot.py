import json
import os
from datetime import UTC, datetime
from hashlib import sha256
from secrets import compare_digest
from typing import Annotated

from contracts.decision import Bundle
from contracts.pilot import PilotComparison, PilotDecision, PilotEntry, PilotJournal, PilotSlice
from fastapi import APIRouter, Depends, HTTPException, Query, Response, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import OperationalError

from arcticflow.api.decisions import build_view
from arcticflow.db import engine
from arcticflow.monitoring.catalog import release_query
from arcticflow.monitoring.pilot_credentials import pilot_token
from arcticflow.monitoring.pilot_log import get_entry, insert_entry, list_entries

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}/pilot-log", tags=["pilot"])
bearer = HTTPBearer(auto_error=False, scheme_name="LocalPilot")


def pilot_actor(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer)],
) -> str:
    token = pilot_token()
    actor = os.environ.get("ARCTICFLOW_PILOT_ACTOR", "local-dispatcher").strip()
    if not token or not 1 <= len(actor) <= 120:
        raise HTTPException(404, "pilot_unavailable")
    if credentials is None or not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(401, "pilot_authentication_required", headers={"WWW-Authenticate": "Bearer"})
    return actor


def get_comparison(connection, scenario_id: str, selected: PilotSlice) -> PilotComparison:
    query = release_query(scenario_id, selected.revision)
    release = connection.execute(query).mappings().one_or_none()
    if release is None:
        raise HTTPException(404, "scenario_data_unavailable")
    bundle = Bundle.model_validate(release["bundle"])
    snapshot = build_view(bundle, selected.as_of, selected.point, selected.cargo, release["digest"])
    if selected.snapshot_id != snapshot.snapshot_id:
        raise HTTPException(409, "pilot_snapshot_changed")
    if snapshot.risk is None:
        raise HTTPException(422, "pilot_slice_has_no_shipment")
    risk = snapshot.risk
    recommendation = next((route for route in risk.strategies if route.strategy == "deliverability"), None)
    name = next((path.label for path in risk.options if recommendation and path.id == recommendation.path_id), None)
    return PilotComparison(
        lot=risk.lot,
        baseline_label=risk.baseline.label,
        baseline_kg=risk.expected_kg,
        recommendation=recommendation,
        recommendation_label=name,
        contingency=snapshot.contingency,
    )


def comparison_digest(comparison: PilotComparison) -> str:
    payload = json.dumps(comparison.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def to_entry(row) -> PilotEntry:
    values = dict(row)
    for key in ("as_of", "created_at"):
        # SQLite returns its stored UTC timestamps without an offset.
        timestamp = values[key]
        if timestamp.tzinfo is None:
            values[key] = timestamp.replace(tzinfo=UTC)
    return PilotEntry.model_validate(values)


def confirm_repeat(row, scenario_id: str, decision: PilotDecision) -> PilotEntry:
    entry = to_entry(row)
    comparable_fields = set(PilotSlice.model_fields) | {"action", "reason", "recommendation_choice"}
    if (
        entry.scenario_id != scenario_id
        or entry.model_dump(include=comparable_fields) != decision.model_dump(include=comparable_fields)
        or comparison_digest(entry.comparison) != decision.comparison_digest
    ):
        raise HTTPException(409, "pilot_client_id_conflict")
    return entry


def validate_choice(comparison: PilotComparison, decision: PilotDecision) -> None:
    choice = decision.recommendation_choice
    if decision.action != "follow_recommendation":
        if choice is not None:
            raise HTTPException(422, "pilot_unexpected_recommendation_choice")
        return

    offered = {"individual"} if comparison.recommendation is not None else set()
    if comparison.contingency and comparison.contingency.status == "proposal":
        offered.update(f"contingency_{plan.strategy}" for plan in comparison.contingency.plans if plan.moves)
    if choice not in offered:
        raise HTTPException(422, "pilot_recommendation_unavailable")


@router.get("", response_model=PilotJournal)
def get_journal(
    scenario_id: str,
    selected: Annotated[PilotSlice, Query()],
    actor: Annotated[str, Depends(pilot_actor)],
    response: Response,
) -> PilotJournal:
    try:
        with engine.connect() as connection:
            comparison = get_comparison(connection, scenario_id, selected)
            rows = list_entries(connection, actor, scenario_id, selected.revision, selected.as_of, selected.point, selected.cargo)
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error
    response.headers["Cache-Control"] = "no-store"
    return PilotJournal(comparison=comparison, comparison_digest=comparison_digest(comparison), entries=[to_entry(row) for row in rows])


@router.post("", response_model=PilotEntry)
def save_decision(
    scenario_id: str,
    decision: PilotDecision,
    actor: Annotated[str, Depends(pilot_actor)],
    response: Response,
) -> PilotEntry:
    response.headers["Cache-Control"] = "no-store"
    client_id = str(decision.client_id)
    try:
        with engine.begin() as connection:
            existing = get_entry(connection, actor, client_id)
            if existing is not None:
                return confirm_repeat(existing, scenario_id, decision)

            comparison = get_comparison(connection, scenario_id, decision)
            if comparison_digest(comparison) != decision.comparison_digest:
                raise HTTPException(409, "pilot_comparison_changed")
            validate_choice(comparison, decision)
            recorded = insert_entry(connection, {
                **decision.model_dump(exclude={"comparison_digest", "client_id"}),
                "actor": actor,
                "client_id": client_id,
                "scenario_id": scenario_id,
                "comparison": comparison.model_dump(mode="json"),
                "created_at": datetime.now(UTC),
            })
            return confirm_repeat(recorded, scenario_id, decision)
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error

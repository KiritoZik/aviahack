import json
import os
from datetime import datetime
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from contracts.decision import UTC, Bundle
from contracts.event_replan import OperatingScenario
from fastapi import APIRouter, HTTPException
from sqlalchemy.exc import OperationalError
from forecast.hydrometeo import HydroArchive, Hydrometeo, hydrometeo_view
from forecast.operating import get_operating_archive
from logistics.routing.event_replan_fixture import CarrierCaseUnavailable, prepare_carrier_case

from arcticflow.api.decisions import Revision, load_release
from arcticflow.db import engine
from arcticflow.monitoring.carrier_ledger import read_record

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")
DEFAULT_ARCHIVE = Path("data/processed/hydrometeo-v1.json")


def read_archive(path: Path) -> HydroArchive:
    return _parse_archive(path.read_bytes())


@lru_cache(maxsize=1)
def _parse_archive(content: bytes) -> HydroArchive:
    raw = json.loads(content)
    archive = HydroArchive.model_validate(raw)
    del raw["id"]
    canonical = json.dumps(
        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if sha256(canonical.encode()).hexdigest() != archive.id:
        raise ValueError("hydrometeo_archive_digest_mismatch")
    return archive


def _decision_snapshot(snapshot_id: str, scenario_id: str, as_of: datetime, revision: str | None) -> dict:
    try:
        with engine.connect() as connection:
            stored = read_record(connection, "snapshot", snapshot_id)
    except OperationalError as error:
        raise HTTPException(503, "database_unavailable") from error
    if stored is None or stored["scenario_id"] != scenario_id:
        raise HTTPException(404, "carrier_snapshot_not_found")
    if datetime.fromisoformat(stored["as_of"]) != as_of or (revision and revision != stored["source_revision"]):
        raise HTTPException(409, "carrier_snapshot_slice_mismatch")
    return stored


@router.get("/hydrometeo", response_model=Hydrometeo)
def get_hydrometeo(
    scenario_id: str,
    as_of: UTC,
    segment: str | None = None,
    revision: Revision = None,
    retrospective: bool = False,
    snapshot_id: str | None = None,
    historical: bool = False,
) -> Hydrometeo:
    pinned = _decision_snapshot(snapshot_id, scenario_id, as_of, revision) if snapshot_id else None
    if pinned is not None:
        revision = pinned["source_revision"]
    release = load_release(scenario_id, revision, with_outcomes=False)
    bundle = Bundle.model_validate(release["bundle"])
    archive = None
    if retrospective:
        try:
            archive_path = Path(
                os.environ.get("ARCTICFLOW_HYDROMETEO_PATH", DEFAULT_ARCHIVE)
            )
            archive = read_archive(archive_path)
        except (OSError, ValueError) as error:
            raise HTTPException(503, "hydrometeo_archive_unavailable") from error
    try:
        if pinned is not None:
            frozen = pinned["after_input"]
            versions = frozen.get("versions", {})
            scenarios = [OperatingScenario.model_validate(s) for s in frozen.get("scenarios", [])]
            return hydrometeo_view(
                bundle, release["digest"], as_of, segment, archive, basin=versions.get("basin"),
                weather_region=versions.get("weather_region"), operating_scenarios=scenarios,
                historical=historical,
            )
        try:
            case = prepare_carrier_case(bundle)
        except CarrierCaseUnavailable:
            case = None
        scenarios = case.specification.scenario_weather if case and case.specification.seasonal else None
        return hydrometeo_view(
            bundle, release["digest"], as_of, segment, archive,
            get_operating_archive() if scenarios is None else None,
            basin=case.basin if case else None, weather_region=case.weather_region if case else None,
            historical=historical, operating_scenarios=scenarios,
        )
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

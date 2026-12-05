import json
import os
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from contracts.decision import UTC, Bundle
from fastapi import APIRouter, HTTPException
from forecast.hydrometeo import HydroArchive, Hydrometeo, hydrometeo_view

from arcticflow.api.decisions import Revision, load_release

router = APIRouter(prefix="/api/v1/scenarios/{scenario_id}")
DEFAULT_ARCHIVE = Path("data/processed/hydrometeo-v1.json")


@lru_cache(maxsize=1)
def read_archive(path: Path) -> HydroArchive:
    raw = json.loads(path.read_bytes())
    archive = HydroArchive.model_validate(raw)
    del raw["id"]
    canonical = json.dumps(
        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    if sha256(canonical.encode()).hexdigest() != archive.id:
        raise ValueError("hydrometeo_archive_digest_mismatch")
    return archive


@router.get("/hydrometeo", response_model=Hydrometeo)
def get_hydrometeo(
    scenario_id: str,
    as_of: UTC,
    segment: str | None = None,
    revision: Revision = None,
    retrospective: bool = False,
) -> Hydrometeo:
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
        return hydrometeo_view(bundle, release["digest"], as_of, segment, archive)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error

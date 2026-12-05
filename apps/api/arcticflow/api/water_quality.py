import os
from pathlib import Path

from fastapi import APIRouter, HTTPException
from forecast.water_quality import WaterQuality

router = APIRouter(prefix="/api/v1")
DEFAULT_REPORT = Path("data/processed/water-quality-v1.json")


@router.get("/water-quality", response_model=WaterQuality)
def get_water_quality() -> WaterQuality:
    path = Path(os.environ.get("ARCTICFLOW_WATER_QUALITY_PATH", DEFAULT_REPORT))
    try:
        return WaterQuality.model_validate_json(path.read_bytes())
    except (OSError, ValueError) as error:
        raise HTTPException(503, "water_quality_unavailable") from error

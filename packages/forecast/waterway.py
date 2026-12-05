"""Public reach and station references. Late outcomes are opened explicitly."""

from datetime import datetime
from functools import lru_cache
import os
from pathlib import Path
from typing import Literal

from contracts.decision import Period, Record, UTC
from pydantic import Field


class WaterwayEvidence(Record):
    release_id: str
    document_date: str
    source_url: str
    document_url: str | None = None
    publication_as_listed: str | None = Field(default=None, exclude_if=lambda value: value is None)
    availability_basis: str
    issued_at: UTC
    known_at: UTC
    sha256: str
    license: str
    basin: Literal["yana", "indigirka"]
    kind: Literal["forecast", "observation", "historical_outcome"]
    segment: str
    validity: Period
    validity_end_known: bool = Field(default=True, exclude_if=lambda value: value)
    measure: Literal[
        "minimum_depth_cm", "minimum_stage_cm", "measured_depth", "first_floating_ice", "stable_ice_onset", "draft_restriction"
    ]
    value: int | str | None
    unit: str
    restriction: str


class WaterwayArchive(Record):
    version: Literal["waterway-evidence-v1", "waterway-outcomes-v1"] = Field(alias="schema")
    records: list[WaterwayEvidence]


@lru_cache(maxsize=2)
def read_waterway_archive(path: Path) -> list[WaterwayEvidence]:
    try:
        return WaterwayArchive.model_validate_json(path.read_bytes()).records
    except FileNotFoundError:
        return []


def waterway_evidence(basin: str, as_of: datetime) -> list[WaterwayEvidence]:
    path = Path(os.environ.get("ARCTICFLOW_WATERWAY_PATH", "data/processed/waterway-evidence-v1.json"))
    return [
        row for row in read_waterway_archive(path)
        if row.basin == basin and row.kind != "historical_outcome" and max(row.issued_at, row.known_at) <= as_of
    ]


def waterway_outcomes(basin: str, as_of: datetime) -> list[WaterwayEvidence]:
    path = Path(os.environ.get("ARCTICFLOW_WATERWAY_OUTCOMES_PATH", "data/processed/waterway-outcomes-v1.json"))
    known = read_waterway_archive(
        Path(os.environ.get("ARCTICFLOW_WATERWAY_PATH", "data/processed/waterway-evidence-v1.json"))
    )
    return [
        row for row in (*known, *read_waterway_archive(path))
        if row.basin == basin and (
            row.kind == "historical_outcome" or (row.kind == "observation" and row.known_at > as_of)
        )
    ]

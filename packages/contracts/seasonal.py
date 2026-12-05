"""Public, offline edition of section-scoped dispatch evidence."""
from datetime import date
from typing import Any, Literal

from pydantic import Field

from contracts.decision import UTC, Record


class EvidenceInterval(Record):
    start: UTC
    end: UTC | None


class SourceArtifact(Record):
    path: str
    kind: str
    sha256: str
    retrieved_at: str | None
    created_at: str | None


class SeasonalEvidence(Record):
    record_id: str
    release_id: str
    document_date: date
    source_url: str
    document_url: str | None = None
    publication_as_listed: str | None
    availability_basis: str
    issued_at: UTC
    known_at: UTC
    sha256: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    artifact_kind: str
    retrieved_at: str | None = None
    artifacts: list[SourceArtifact] = Field(default_factory=list)
    license: str
    basin: str
    section_id: str
    segment: str
    kind: Literal["observation", "forecast", "notice"]
    authority: Literal["official_forecast", "binding_order", "status_summary", "indicative_schedule", "scenario_confirmation"]
    measure: str
    value: int | str | None
    unit: str
    validity: EvidenceInterval
    validity_end_known: bool
    state: Literal["open", "closed", "ambiguous", "planned"] | None = None
    restriction: str
    coverage: dict[str, Any]


class SeasonalEdition(Record):
    edition: Literal["seasonal-evidence-v1"] = Field(alias="schema")
    records: list[SeasonalEvidence]

from typing import Annotated, Literal

from pydantic import UUID4, Field, StringConstraints

from contracts.contingency import Contingency
from contracts.decision import UTC, Record, Strategy

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
ScopeKey = Annotated[str, Field(min_length=1, max_length=120)]
DecisionAction = Literal["follow_recommendation", "keep_baseline", "other", "defer"]
RecommendationChoice = Literal["individual", "contingency_deliverability", "contingency_cost", "contingency_time"]


class PilotSlice(Record):
    revision: Digest
    snapshot_id: str = Field(min_length=1, max_length=1000)
    as_of: UTC
    point: ScopeKey
    cargo: ScopeKey


class PilotDecision(PilotSlice):
    client_id: UUID4
    comparison_digest: Digest
    action: DecisionAction
    recommendation_choice: RecommendationChoice | None = None
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


class PilotComparison(Record):
    lot: str
    baseline_label: str
    baseline_kg: int | None
    recommendation: Strategy | None
    recommendation_label: str | None
    contingency: Contingency | None


class PilotEntry(PilotSlice):
    client_id: UUID4
    scenario_id: str
    actor: str
    action: DecisionAction
    recommendation_choice: RecommendationChoice | None
    reason: str
    comparison: PilotComparison
    created_at: UTC


class PilotJournal(Record):
    comparison: PilotComparison
    comparison_digest: Digest
    entries: list[PilotEntry]

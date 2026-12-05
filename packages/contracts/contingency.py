"""Versioned reserve assumptions and comparable shipment plans."""

from datetime import UTC
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, model_validator

Timestamp = Annotated[AwareDatetime, AfterValidator(lambda value: value.astimezone(UTC))]
Nonnegative = Annotated[int, Field(ge=0)]
StrategyName = Literal["deliverability", "cost", "time"]


class ContingencyRecord(BaseModel, extra="forbid"):
    pass


class EmergencyTrip(ContingencyRecord):
    path_id: str
    known_at: Timestamp
    source_ref: str = Field(min_length=1)
    assumptions: str = Field(min_length=1)
    fixed_cost_rub: Nonnegative


class ContingencyCase(ContingencyRecord):
    known_at: Timestamp
    source_ref: str = Field(min_length=1)
    exposure_basis: str = Field(min_length=1)
    shortfall_rub_kg: Nonnegative
    shortfall_scenarios_rub_kg: list[Nonnegative] = Field(default_factory=list, exclude_if=lambda rates: not rates)
    emergency: list[EmergencyTrip]

    @model_validator(mode="after")
    def unique_trips(self):
        path_ids = {trip.path_id for trip in self.emergency}
        if len(path_ids) != len(self.emergency):
            raise ValueError("Duplicate emergency route metadata")
        return self


class ContingencyCandidate(ContingencyRecord):
    path_id: str
    label: str
    modes: list[Literal["river", "sea", "road", "air"]]
    resources: list[str]
    status: Literal["feasible", "conditional", "excluded", "standby"]
    capacity_kg: Nonnegative
    acceptance_at: Timestamp
    latest_start: Timestamp
    known_at: Timestamp
    source_ref: str
    assumptions: str | None
    reasons: list[str]
    fixed_cost_rub: Nonnegative
    rate_rub_kg: float = Field(ge=0, allow_inf_nan=False)
    exposure_points: Nonnegative


class ContingencyMove(ContingencyRecord):
    path_id: str
    kg: Nonnegative
    volume_m3: float = Field(ge=0)
    cost_rub: Nonnegative


class ContingencyLoad(ContingencyRecord):
    moves: list[ContingencyMove]
    deadline_kg: Nonnegative
    shortfall_kg: Nonnegative
    remaining_kg: Nonnegative
    transport_cost_rub: Nonnegative
    shortfall_cost_rub: Nonnegative
    total_cost_rub: Nonnegative
    exposure_kg_points: Nonnegative
    latest_start: Timestamp | None
    acceptance_at: Timestamp | None


class ContingencyPlan(ContingencyLoad):
    strategy: StrategyName
    latest_start: Timestamp
    acceptance_at: Timestamp


class EconomicScenario(ContingencyRecord):
    shortfall_rub_kg: Nonnegative
    load: ContingencyLoad


class Contingency(ContingencyRecord):
    origin_class: Literal["synthetic"] = "synthetic"
    known_at: Timestamp
    source_ref: str
    exposure_basis: str
    deadline: Timestamp
    baseline_kg: Nonnegative | None
    baseline_cost_rub: Nonnegative | None
    shortfall_rub_kg: Nonnegative
    shortfall_without_reserve_rub: Nonnegative | None
    status: Literal["proposal", "no_solution", "conditional", "fulfilled"]
    candidates: list[ContingencyCandidate]
    plans: list[ContingencyPlan]
    economic: ContingencyLoad | None
    economic_scenarios: list[EconomicScenario] = Field(default_factory=list, exclude_if=lambda scenarios: not scenarios)

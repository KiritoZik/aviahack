"""Scenario economics for a fixed cohort delivered to the same final receivers."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

Stage = Literal["pilot", "scale"]


@dataclass(frozen=True)
class Assumptions:
    label: str
    replacement_percent_of_air: int
    timely_gain_pp: int
    air_rub_t: int
    alternative_rub_t: int
    early_extra_rub_t: int


ASSUMPTIONS = (
    Assumptions("Осторожный", 20, 3, 160_000, 80_000, 15_000),
    Assumptions("Базовый", 50, 6, 240_000, 60_000, 10_000),
)
PILOT_BUDGET = {
    "Работа команды": 1_750_000,
    "Инфраструктура": 150_000,
    "Обучение и связь": 100_000,
    "Резерв": 300_000,
}


class EconomicsCase(BaseModel):
    label: str
    replacement_percent_of_air: int
    timely_gain_pp: int
    air_rub_t: int
    alternative_rub_t: int
    early_extra_rub_t: int
    timely_kg: int
    emergency_air_kg: int
    replaced_kg: int
    logistics_cost_rub: int
    logistics_savings_rub: int
    net_effect_rub: int
    break_even_cohort_t: int


class Economics(BaseModel):
    stage: Stage
    cohort_t: int
    timely_before_kg: int
    emergency_before_kg: int
    logistics_before_rub: int
    it_cost_rub: int
    budget_rub: dict[str, int]
    cases: list[EconomicsCase]


def project(stage: Stage, cohort_t: int) -> Economics:
    """Costs are assumed constant per tonne. The two improved groups are disjoint."""
    timely_before = cohort_t * 850
    emergency_before = cohort_t * 50
    logistics_before = cohort_t * 35_000
    budget = PILOT_BUDGET if stage == "pilot" else {"Сопровождение за сезон": 1_200_000}
    it_cost = sum(budget.values())
    cases = []
    for case in ASSUMPTIONS:
        replaced = emergency_before * case.replacement_percent_of_air // 100
        newly_timely = cohort_t * 10 * case.timely_gain_pp
        savings = (replaced * (case.air_rub_t - case.alternative_rub_t)
                   - newly_timely * case.early_extra_rub_t) // 1000
        savings_per_t = savings // cohort_t
        cases.append(EconomicsCase(
            **vars(case),
            timely_kg=timely_before + newly_timely,
            emergency_air_kg=emergency_before - replaced,
            replaced_kg=replaced,
            logistics_cost_rub=logistics_before - savings,
            logistics_savings_rub=savings,
            net_effect_rub=savings - it_cost,
            break_even_cohort_t=(it_cost + savings_per_t - 1) // savings_per_t,
        ))
    return Economics(stage=stage, cohort_t=cohort_t, timely_before_kg=timely_before,
                     emergency_before_kg=emergency_before, logistics_before_rub=logistics_before,
                     it_cost_rub=it_cost, budget_rub=budget, cases=cases)

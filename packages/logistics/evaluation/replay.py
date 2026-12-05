from contracts.decision import Evaluation, Evidence, Snapshot


def compare(view: Snapshot, outcomes: list[Evidence]) -> Evaluation:
    return Evaluation(
        snapshot_id=view.snapshot_id,
        evidence_known=view.evidence,
        observed=[r for r in outcomes if r.known_at <= view.as_of] if view.risk else [],
        later=[r for r in outcomes if r.known_at > view.as_of] if view.risk else [],
        baseline_kg=view.risk.expected_kg if view.risk else None,
        alternatives=view.risk.strategies if view.risk else [],
        comparison_basis=(
            "Расчёт исходного и альтернативного рейсов использует одну партию и одни брони. "
            "Промеры и ограничение относятся к участку Яны. Октябрьская авиадоставка относится "
            "к другим партиям. История не подтверждает исполнение учебного рейса."
            if view.scenario_id.startswith("yana-") else
            "Одинаковые окна, объём партии и брони на дату решения. Исторический итог относится ко всему пункту выгрузки."
        ),
    )

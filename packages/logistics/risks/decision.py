from datetime import datetime, timedelta

from contracts.decision import Evidence, Path, Period, Resource, Risk, Shipment, Strategy
from forecast.evidence import known_reports, reports_for_passage
from forecast.river import PassageForecast

from logistics.routing.paths import assess


def passage_context(
    paths: list[Path], reports: list[Evidence], as_of: datetime
) -> tuple[str, list[str]]:
    known = known_reports(reports, as_of)
    passages = dict.fromkeys(
        (leg.segment, leg.start, leg.end)
        for path in paths
        for leg in path.legs
        if leg.operation == "sail" and leg.mode in ("river", "sea")
    )
    details = []
    sources: dict[str, None] = {}
    for segment, start, end in passages:
        for report in reports_for_passage(known, segment, start, end):
            full = report.period.start <= start and end <= report.period.end
            coverage = "весь переход" if full else "часть перехода"
            details.append(
                f"{segment} ({start:%d.%m %H:%M} – {end:%d.%m %H:%M} UTC), "
                f"{coverage} — {report.measure} · {report.value} ({report.unit})."
            )
            sources[report.source_ref] = None
    if not details:
        return (
            "Внешних сведений, совпадающих с участком и временем водного перехода, нет.",
            [],
        )
    return "Сведения на время водных переходов. " + " ".join(details), list(sources)


def evaluate(
    shipment: Shipment,
    fleet: list[Resource],
    evidence: list[Evidence],
    as_of: datetime,
    accepted: int,
    forecasts: dict[str, PassageForecast] | None = None,
    timely_accepted: int | None = None,
) -> Risk:
    evidence = known_reports(evidence, as_of)
    resources = {r.id: r for r in fleet}
    received_by_deadline = accepted if timely_accepted is None else timely_accepted
    remaining = max(0, shipment.mass_kg - accepted)
    reserve = min(remaining, shipment.reserve_kg)
    base = assess(
        shipment.baseline, shipment, resources, as_of, remaining - reserve, {}, forecasts, evidence
    )
    # The correction preserves the original trip, including its positioning interval.
    protected = {}
    if base.status != "excluded" and base.kg:
        for action in base.actions:
            for rid in action.resources:
                if rid in resources:
                    bookings = protected.setdefault(rid, [])
                    if bookings:
                        bookings[0].end = action.end
                    else:
                        bookings.append(Period(
                            start=action.start - timedelta(hours=resources[rid].approach_h),
                            end=action.end,
                        ))
    alternative_kg = remaining - base.kg if shipment.reroute_unshipped else reserve
    options = [
        assess(path, shipment, resources, as_of, alternative_kg, protected, forecasts, evidence)
        for path in shipment.alternatives
    ]
    expected = (
        None
        if base.status == "conditional" and remaining > reserve
        else received_by_deadline + base.kg
    )
    feasible = [p for p in options if p.status == "feasible" and p.kg]
    strategies = []
    if feasible and expected is not None and alternative_kg > 0:
        best = max(p.kg for p in feasible)
        tied = [p for p in feasible if p.kg == best]
        for name, score in (
            ("deliverability", lambda p: (p.exposure, p.cost_rub)),
            ("cost", lambda p: (p.cost_rub, p.exposure)),
            (
                "time",
                lambda p: (
                    max(base.acceptance_at, p.acceptance_at)
                    if base.kg
                    else p.acceptance_at,
                    p.cost_rub,
                ),
            ),
        ):
            p = min(tied, key=lambda x: (score(x), x.id))
            strategies.append(
                Strategy(
                    strategy=name,
                    path_id=p.id,
                    deadline_kg=expected + p.kg,
                    remaining_kg=remaining - base.kg - p.kg,
                    total_cost_rub=base.cost_rub + p.cost_rub,
                    final_at=max(base.acceptance_at, p.acceptance_at)
                    if base.kg
                    else p.acceptance_at,
                )
            )
    # Report the last decision time for the largest still achievable volume.
    # A later departure for only part of the cargo must not extend this deadline.
    timing = [p for p in options if p.status == "feasible" and p.kg]
    if not timing and alternative_kg:
        for path, option in zip(shipment.alternatives, options):
            if "Прошёл срок мобилизации" in option.reasons:
                prior = assess(path, shipment, resources, option.latest_start, alternative_kg,
                               protected, forecasts, evidence)
                if prior.status == "feasible" and prior.kg:
                    timing.append(prior)
    best_kg = max((p.kg for p in timing), default=0)
    latest = max((p.latest_start for p in timing if p.kg == best_kg), default=None)
    missing = [
        reason
        for p in [base, *options]
        if p.status == "conditional"
        for reason in p.reasons
    ]
    status = (
        "fulfilled"
        if expected is not None and expected >= shipment.mass_kg
        else "proposal"
        if strategies
        else "conditional"
        if missing or expected is None
        else "no_solution"
    )
    context, source_refs = passage_context(
        [shipment.baseline, *shipment.alternatives], evidence, as_of
    )
    return Risk(
        shipment_id=shipment.id,
        lot=shipment.lot,
        priority=shipment.priority,
        deadline=shipment.deadline,
        segment=base.actions[-1].segment,
        expected_kg=expected,
        shortfall_kg=None if expected is None else max(0, shipment.mass_kg - expected),
        latest_start=latest,
        slack_h=(latest - as_of).total_seconds() / 3600 if latest else None,
        status=status,
        basis=(
            "Расчёт для учебной партии при заданных ставках, флоте и окнах. "
            "Для каждого дня перехода использован осторожный прогноз глубины. "
            "Сквозной допуск по льду и ширине принят как условие сценария. "
            "Переназначить можно только остаток этой партии на складе."
            if forecasts else
            "Прямой рейс и независимый остаток на складе. "
            "Расписание, ставки, глубины и вместимость заданы сценарием. " + context
        ),
        source_refs=source_refs,
        missing=missing,
        baseline=base,
        options=options,
        strategies=strategies,
    )

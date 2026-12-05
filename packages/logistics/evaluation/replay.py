from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from math import isfinite

from contracts.decision import (
    Bundle,
    Evaluation,
    Evidence,
    HydroCheck,
    HydroValidation,
    Outcome,
    Snapshot,
    StationIceCase,
    StationIceCheck,
)
from forecast.evidence import known_reports
from forecast.river import (
    DAILY_DEPTH_FORECAST,
    DAILY_DEPTH_OBSERVATION,
    DAY,
    passage_days,
)


def sounding_depth_cm(outcome: Evidence) -> float | None:
    if outcome.unit != "см" or not (
        outcome.measure == DAILY_DEPTH_OBSERVATION
        or outcome.measure.startswith("Промер глубины на ")
    ):
        return None
    try:
        depth = float(outcome.value)
    except ValueError:
        return None
    return depth if isfinite(depth) and depth >= 0 else None


def hydro_validation(
    view: Snapshot, outcomes: list[Evidence], zones: dict[str, timezone]
) -> dict[tuple[str, date], HydroValidation]:
    soundings = {}
    for outcome in sorted(outcomes, key=lambda r: max(r.known_at, r.issued_at)):
        depth = sounding_depth_cm(outcome)
        if depth is not None:
            key = outcome.segment, outcome.period.start, outcome.period.end
            soundings.setdefault(key, (outcome, depth))

    validation = {}
    for report in sorted(
        known_reports(view.evidence, view.as_of), key=lambda r: r.issued_at
    ):
        tz = zones.get(report.segment)
        if (
            tz is None
            or report.kind != "forecast"
            or report.measure != DAILY_DEPTH_FORECAST
            or report.unit != "см"
        ):
            continue
        first_date = report.period.start.astimezone(tz).date()
        for prediction in report.daily or []:
            day = prediction.day
            start = datetime.combine(day, time.min, tz)
            end = start + DAY
            if not report.period.start <= start < end <= report.period.end:
                continue
            actual, actual_cm = soundings.get(
                (report.segment, start, end), (None, None)
            )
            available_at = max(actual.issued_at, actual.known_at) if actual else None
            if available_at is not None and (
                available_at < start
                or available_at <= max(report.issued_at, report.known_at)
            ):
                actual, actual_cm, available_at = None, None, None
            validation[report.segment, day] = HydroValidation(
                segment=report.segment,
                target_date=day,
                horizon_days=(day - first_date).days + 1,
                forecast_issued_at=report.issued_at,
                forecast_source_ref=report.source_ref,
                forecast_depth_cm=prediction.estimate_cm,
                cautious_depth_cm=prediction.cautious_cm,
                historical_mae_cm=prediction.historical_mae_cm,
                persistence_mae_cm=prediction.persistence_mae_cm,
                n=prediction.n,
                actual_depth_cm=actual_cm,
                actual_available_at=available_at,
                actual_source_ref=actual.source_ref if actual else None,
                absolute_error_cm=round(abs(prediction.estimate_cm - actual_cm), 1)
                if actual_cm is not None
                else None,
            )
    return validation


def hydro_checks(
    bundle: Bundle,
    zones: dict[str, timezone],
    validation: dict[tuple[str, date], HydroValidation],
) -> list[HydroCheck]:
    checks = []
    shipment = bundle.shipment
    for path in (shipment.baseline, *shipment.alternatives):
        for leg in path.legs:
            tz = zones.get(leg.segment)
            if tz is None or leg.mode != "river" or leg.operation != "sail":
                continue
            required = (
                (Decimal(str(leg.draft_m)) + Decimal(str(leg.margin_m))) * 100
                if leg.draft_m is not None
                and isfinite(leg.draft_m)
                and isfinite(leg.margin_m)
                else None
            )
            for day in passage_days(leg.start, leg.end, tz):
                row = validation.get((leg.segment, day))
                if row is None:
                    continue
                forecast_passable = enough_depth(row.cautious_depth_cm, required)
                actual_passable = enough_depth(row.actual_depth_cm, required)
                checks.append(
                    HydroCheck(
                        **row.model_dump(exclude={"horizon_days", "absolute_error_cm"}),
                        path_id=path.id,
                        path_label=path.label,
                        required_depth_cm=float(required)
                        if required is not None
                        else None,
                        forecast_passable=forecast_passable,
                        actual_passable=actual_passable,
                        same_condition=forecast_passable == actual_passable
                        if forecast_passable is not None and actual_passable is not None
                        else None,
                    )
                )
    return checks


def enough_depth(depth: float | None, required: Decimal | None) -> bool | None:
    if depth is None or not isfinite(depth) or required is None:
        return None
    return Decimal(str(depth)) >= required


def station_ice_checks(cases: list[StationIceCase], as_of: datetime) -> list[StationIceCheck]:
    checks = []
    for case in cases:
        forecast = case.forecast
        if forecast.known_at > as_of:
            continue
        report = case.report if case.report.published_at <= as_of else None
        window = forecast.validity
        checks.append(StationIceCheck(
            forecast=forecast,
            report=report,
            reported_inside_window=(window.start <= report.published_at < window.end) if report else None,
        ))
    return checks


def compare(
    view: Snapshot, outcomes: Sequence[Outcome], bundle: Bundle | None = None
) -> Evaluation:
    historical = (
        [r for r in outcomes if isinstance(r, Evidence) and r.kind == "historical_outcome"] if view.risk else []
    )
    zones = (
        {
            series.segment: timezone(timedelta(hours=series.local_offset_h))
            for series in bundle.hydro
        }
        if view.risk and bundle
        else {}
    )
    validation = hydro_validation(view, historical, zones) if zones else {}
    return Evaluation(
        ice_checks=station_ice_checks([r for r in outcomes if isinstance(r, StationIceCase)], view.as_of),
        snapshot_id=view.snapshot_id,
        published_facts=view.published_facts,
        later_published_facts=[f for f in bundle.published_facts if max(f.known_at, f.as_at) > view.as_of] if bundle else [],
        evidence_known=view.evidence,
        observed=[r for r in historical if max(r.issued_at, r.known_at) <= view.as_of],
        later=[r for r in historical if max(r.issued_at, r.known_at) > view.as_of],
        baseline_kg=view.risk.expected_kg if view.risk else None,
        alternatives=view.risk.strategies if view.risk else [],
        hydro_checks=hydro_checks(bundle, zones, validation)
        if view.risk and bundle
        else [],
        hydro_validation=sorted(
            validation.values(), key=lambda row: (row.segment, row.target_date)
        ),
        comparison_basis=(
            "Расчёт исходного и альтернативного рейсов использует одну партию и одни брони. "
            "Суточный промер Куйгинского переката проверяет глубину на дату расчётного прохода "
            "при учебной осадке с запасом. Сквозной допуск, движение судна и приёмку груза эта "
            "проверка не устанавливает. Октябрьская авиадоставка относится к другим партиям."
            if view.scenario_id.startswith("yana-")
            else "Одинаковые окна, объём партии и брони на дату решения. Исторический итог относится ко всему пункту выгрузки."
        ),
    )

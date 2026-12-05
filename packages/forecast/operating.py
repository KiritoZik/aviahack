"""Combine archived weather and local water models at an immutable decision cutoff."""

from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
import json
import os
from pathlib import Path

from contracts.decision import Bundle, Evidence, Leg, Period
from contracts.event_replan import DepthCondition, OperatingScenario
from forecast.evidence import known_reports, reports_for_passage
from forecast.ice import FIRST_FLOATING_ICE
from forecast.river import DAILY_DEPTH_FORECAST, forecast
from forecast.stations import station_level_forecast

DEFAULT_ARCHIVE = Path("data/processed/gefs-operating-v1.json")
GEFS_MEMBERS = ("c00", "p01", "p02")
GEFS_LEADS = (6, 24, 48, 72, 120)
EXPECTED_FIELDS = {(member, lead) for member in GEFS_MEMBERS for lead in GEFS_LEADS}
DISPLAY_RIVERS = {"Яна": "yana", "Индигирка": "indigirka"}


def forecast_basin(bundle: Bundle) -> str | None:
    """Recover the basin of older source bundles that predate a carrier profile."""
    river = bundle.station_levels.river if bundle.station_levels else None
    if river in DISPLAY_RIVERS:
        return DISPLAY_RIVERS[river]
    return next(
        (DISPLAY_RIVERS[name] for series in bundle.hydro
         if (name := series.segment.partition(" · ")[0]) in DISPLAY_RIVERS),
        None,
    )


def read_operating_archive(path: Path) -> dict:
    # Cache parsing by the actual bytes so even a same-size atomic replacement
    # with a preserved modification time is visible on the next request.
    return _parse_operating_archive(path.read_bytes(), path)


@lru_cache(maxsize=2)
def _parse_operating_archive(content: bytes, path: Path) -> dict:
    archive = json.loads(content)
    if archive["schema"] != "gefs-operating-v1":
        raise ValueError(f"Unknown GEFS archive schema in {path}")
    return archive


def get_operating_archive() -> dict:
    path = Path(os.environ.get("ARCTICFLOW_GEFS_PATH", DEFAULT_ARCHIVE))
    try:
        return read_operating_archive(path)
    except FileNotFoundError:
        return {"records": []}


def select_weather(archive: dict, as_of: datetime, weather_region: str | None = None) -> list[dict]:
    """Select one complete release using each source object's archive timestamp."""
    candidates = defaultdict(list)
    for row in archive["records"]:
        if (
            (weather_region is None or weather_region in row["regions"])
            and datetime.fromisoformat(row["issued_at"]) <= as_of
            and datetime.fromisoformat(row["known_at"]) <= as_of
            and as_of < datetime.fromisoformat(row["issued_at"]) + timedelta(hours=max(GEFS_LEADS))
        ):
            candidates[row["release_id"]].append(row)
    for release_id in sorted(candidates, reverse=True):
        rows = candidates[release_id]
        if (
            len(rows) == len(EXPECTED_FIELDS)
            and {(row["member"], row["lead_hours"]) for row in rows} == EXPECTED_FIELDS
        ):
            return rows
    return []


def water_legs(bundle: Bundle, as_of: datetime) -> list[Leg]:
    shipments = [bundle.shipment]
    if bundle.allocation and bundle.allocation.known_at <= as_of:
        shipments.extend(demand.shipment for demand in bundle.allocation.demands)
    legs = (
        leg
        for shipment in shipments
        for path in [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]
        for leg in path.legs
        if leg.mode == "river" and leg.operation == "sail"
    )
    return list({(leg.segment, leg.start, leg.end, leg.depth_m): leg for leg in legs}.values())


def water_conditions(
    bundle: Bundle, as_of: datetime, *, depth_legs: list[Leg] | None = None, depth_known_at: datetime | None = None,
) -> list[DepthCondition]:
    conditions = []
    for series in bundle.hydro:
        water = forecast(series, as_of)
        for report in water.reports:
            for day in report.daily or ():
                start = datetime.combine(day.day, time.min, water.tz)
                is_depth = report.measure == DAILY_DEPTH_FORECAST
                conditions.append(
                    DepthCondition(
                        segment=series.segment,
                        validity=Period(start=start, end=start + timedelta(days=1)),
                        known_at=report.known_at,
                        source_ref=report.source_ref,
                        depth_cm=day.cautious_cm if is_depth else None,
                        level_cm=day.estimate_cm if not is_depth else None,
                        status="unknown" if is_depth and day.cautious_cm is None else "forecast",
                        note=(
                            "Глубина по локальной модели и ошибкам ранее опубликованных выпусков."
                            if is_depth
                            else f"Уровень от нуля гидропоста {series.gauge}."
                        ),
                    )
                )

    if bundle.station_levels:
        tz = timezone(timedelta(hours=bundle.station_levels.local_offset_h))
        for point in bundle.station_levels.gauges:
            station = station_level_forecast(bundle, as_of, point, "operating")
            report = station.forecast
            if report is None:
                continue
            for day in report.daily or ():
                start = datetime.combine(day.day, time.min, tz)
                conditions.append(
                    DepthCondition(
                        segment=report.segment,
                        validity=Period(start=start, end=start + timedelta(days=1)),
                        known_at=report.known_at,
                        source_ref=report.source_ref,
                        level_cm=day.estimate_cm,
                        note=f"Уровень от нуля гидропоста {station.gauge}.",
                    )
                )

    if depth_legs is None:
        depth_legs = water_legs(bundle, as_of) if forecast_basin(bundle) == "indigirka" else []
    for leg in depth_legs:
        conditions.append(
            DepthCondition(
                segment=leg.segment,
                validity=Period(start=leg.start, end=leg.end),
                known_at=depth_known_at or bundle.known_at,
                source_ref=f"{bundle.id} · учебный паспорт плеча {leg.segment}",
                depth_cm=leg.depth_m * 100 if leg.depth_m is not None else None,
                passport_depth=True,
                status="scenario" if leg.depth_m is not None else "unknown",
                note=(
                    "Глубина из учебного паспорта плеча."
                    if leg.depth_m is not None
                    else "Нужен промер именно этого рукава на весь интервал перехода."
                ),
            )
        )
    return conditions


def weather_conditions(bundle: Bundle, as_of: datetime, rows, region, wind_limits, legs):
    conditions = []
    segments = sorted({leg.segment for leg in legs})
    reports = known_reports(bundle.evidence, as_of)
    ordered = sorted(rows, key=lambda row: row["lead_hours"])
    for previous, row in zip(ordered, ordered[1:]):
        start = datetime.fromisoformat(previous["valid_to"])
        end = datetime.fromisoformat(row["valid_to"])
        if end <= as_of:
            continue
        weather = row["regions"][region]
        left = previous["regions"][region]
        # Bound the bracket by the larger of the two sampled endpoint maxima.
        wind_source = max((previous, row), key=lambda sample: sample["regions"][region]["wind_10m_max_m_s"])
        wind = wind_source["regions"][region]["wind_10m_max_m_s"]
        air_min = min(left["air_temp_min_c"], weather["air_temp_min_c"])
        air_max = max(left["air_temp_max_c"], weather["air_temp_max_c"])
        for segment in segments:
            related = [
                report for report in reports_for_passage(reports, segment, start, end)
                if report.measure == FIRST_FLOATING_ICE
            ]
            if related:
                ice_reason = "Официальный прогноз первых плавучих форм: " + "; ".join(
                    f"{report.value} ({report.source_ref})" for report in related
                ) + ". Для допуска нужно подтверждение по участку."
            elif air_min <= 0:
                ice_reason = "На части сетки воздух до 0 °C и ниже. Для оценки льда нужны местные наблюдения."
            else:
                ice_reason = "Обе точки прогноза выше 0 °C. Нужен ледовый бюллетень по участку."
            conditions.append(
                DepthCondition(
                    segment=segment,
                    validity=Period(start=max(start, as_of), end=end),
                    known_at=max(row["known_at"], previous["known_at"]),
                    source_ref=row["source_url"],
                    status="scenario",
                    note="Погода по сетке GEFS. Ветер берётся по максимуму двух соседних прогнозных точек.",
                    wind_m_s=wind,
                    wind_limit_m_s=wind_limits.get(segment),
                    wind_source_ref=wind_source["source_url"],
                    air_temp_min_c=air_min,
                    air_temp_max_c=air_max,
                    precip_6h_mean_mm=weather["precip_6h_mean_mm"],
                    weather_lead_hours=row["lead_hours"],
                    ice_reason=ice_reason,
                )
            )
    return conditions


def build_operating_scenarios(
    bundle: Bundle,
    as_of: datetime,
    archive: dict | None = None,
    *,
    dispatch_wind_limits: dict[str, float] | None = None,
    weather_region: str | None = None,
    sailing_legs: list[Leg] | None = None,
    depth_legs: list[Leg] | None = None,
    depth_known_at: datetime | None = None,
) -> list[OperatingScenario]:
    if as_of < bundle.known_at:
        return []
    legs = water_legs(bundle, as_of) if sailing_legs is None else sailing_legs
    water = water_conditions(bundle, as_of, depth_legs=depth_legs, depth_known_at=depth_known_at)
    region = weather_region or forecast_basin(bundle)
    rows = select_weather(archive if archive is not None else get_operating_archive(), as_of, region) if region else []
    limits = dispatch_wind_limits or {}
    if not rows:
        # Keep the versioned dispatch limit when the input needed to check it
        # is missing. Even a valid sounding alone cannot clear those legs.
        missing_wind = [
            DepthCondition(
                segment=leg.segment,
                validity=Period(start=leg.start, end=leg.end),
                known_at=as_of,
                source_ref="https://registry.opendata.aws/noaa-gefs/",
                status="unknown",
                wind_limit_m_s=limits[leg.segment],
            )
            for leg in legs
            if leg.segment in limits and leg.end > as_of
        ]
        conditions = [*water, *missing_wind]
        return [
            OperatingScenario(
                scenario_id="local-water",
                weight=1,
                known_at=max(row.known_at for row in conditions),
                calibration_status="Погода и лёд неизвестны. Вода по локальным источникам.",
                conditions=conditions,
                use_for_dispatch=bool(missing_wind),
            )
        ] if conditions else []

    release_id = rows[0]["release_id"]
    # Fix availability of the common release across all three selected members.
    known_at = max(datetime.fromisoformat(row["known_at"]) for row in rows)
    return [
        OperatingScenario(
            scenario_id=f"{release_id}-{member}",
            weight=1,
            weather_release_id=release_id,
            known_at=known_at,
            calibration_status=(
                "Три выбранных члена GEFS с равными весами. Для льда требуется местная калибровка."
            ),
            use_for_dispatch=member == "c00" and bool(limits),
            conditions=[
                *water,
                *weather_conditions(
                    bundle, as_of, (row for row in rows if row["member"] == member), region, limits, legs
                ),
            ],
        )
        for member in GEFS_MEMBERS
    ]


def weather_evidence(
    bundle: Bundle,
    as_of: datetime,
    segment: str,
    archive: dict | None,
    *,
    weather_region: str | None = None,
    operating_scenarios: list[OperatingScenario] | None = None,
) -> Evidence | None:
    if operating_scenarios is not None:
        matches = [
            (scenario, condition)
            for scenario in operating_scenarios if scenario.weather_release_id
            and scenario.known_at <= as_of
            for condition in scenario.conditions
            if condition.segment == segment and condition.known_at <= as_of
            and condition.weather_lead_hours is not None
        ]
        if not matches:
            return None
        lead = matches[0][1]
        issue = lead.validity.end - timedelta(hours=lead.weather_lead_hours)
        known_at = max(max(scenario.known_at, condition.known_at) for scenario, condition in matches)
        end = max(condition.validity.end for _, condition in matches)
        scenario = matches[0][0]
        if not scenario.weather_release_id.startswith("gefs-"):
            return Evidence(
                kind="forecast",
                segment=segment,
                measure="Учебное погодное условие",
                unit="выпуск",
                value=f"{scenario.weather_release_id} · {issue:%d.%m %H:%M} UTC",
                issued_at=issue,
                known_at=known_at,
                period=Period(
                    start=min(condition.validity.start for _, condition in matches),
                    end=end,
                ),
                source_ref=lead.source_ref,
                quality=scenario.calibration_status,
            )
    else:
        region = weather_region or forecast_basin(bundle)
        rows = select_weather(archive, as_of, region) if region and archive is not None else []
        if not rows or segment not in {leg.segment for leg in water_legs(bundle, as_of)}:
            return None
        issue = datetime.fromisoformat(rows[0]["issued_at"])
        known_at = max(datetime.fromisoformat(row["known_at"]) for row in rows)
        end = max(datetime.fromisoformat(row["valid_to"]) for row in rows)
    return Evidence(
        kind="forecast",
        segment=segment,
        measure="Погода по сетке GEFS",
        unit="выпуск",
        value=f"GEFS · {issue:%d.%m %H:%M} UTC",
        issued_at=issue,
        known_at=known_at,
        period=Period(start=issue + timedelta(hours=min(GEFS_LEADS)), end=end),
        source_ref="https://registry.opendata.aws/noaa-gefs/",
        quality=(
            "Контрольный и два возмущённых члена. Сетка 0,5°. "
            "Горизонты 6, 24, 48, 72 и 120 ч. "
            "Доступность каждого файла проверена по времени размещения в архиве NOAA."
        ),
    )

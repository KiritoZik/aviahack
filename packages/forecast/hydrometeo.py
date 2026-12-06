from datetime import UTC as utc_timezone
from datetime import date, datetime, timedelta
from typing import Literal

from pydantic import Field

from contracts.decision import UTC, Bundle, Evidence, Record
from contracts.event_replan import OperatingScenario

from forecast.evidence import known_reports
from forecast.ice import FIRST_FLOATING_ICE
from forecast.operating import build_operating_scenarios, forecast_basin, weather_evidence
from forecast.waterway import WaterwayEvidence, waterway_evidence, waterway_outcomes


class ArchiveSource(Record):
    source_ref: str
    credit: str
    license: str
    available_at: UTC


class DailyWeather(Record):
    day: date
    hours: int
    tavg_c: float | None
    precip_mm: float | None
    wind_m_s: float | None


class WeatherArchive(Record):
    location: str
    latitude: float
    longitude: float
    hours: int
    first_day: date
    last_day: date
    source: ArchiveSource
    days: list[DailyWeather]


class DischargeMetric(Record):
    horizon_days: int
    train_pairs: int
    test_pairs: int
    test_seasons: list[int]
    ridge_mae_m3s: float
    persistence_mae_m3s: float
    ridge_rmse_m3s: float
    persistence_rmse_m3s: float


class DischargeReading(Record):
    day: date
    value_m3s: float
    flag: Literal["A", "P"]


class DischargeArchive(Record):
    location: str
    station_code: str
    days: int
    approved_days: int
    first_day: date
    last_day: date
    recent_values: list[DischargeReading]
    source: ArchiveSource
    train_years: tuple[int, int]
    test_years: tuple[int, int]
    benchmark: list[DischargeMetric]


class BasinArchive(Record):
    weather: WeatherArchive
    discharge: DischargeArchive


class ArchiveCoverage(Record):
    weather_stations: int
    stations_with_2026: int
    issued_weather_runs: int
    marine_charts: int
    marine_layers: int
    labelled_river_ice_seasons: int
    ice_source_ref: str
    station_source_ref: str


class HydroArchive(Record):
    id: str
    coverage: ArchiveCoverage
    basins: dict[str, BasinArchive]


class Research(Record):
    archive_id: str
    coverage: ArchiveCoverage
    weather: WeatherArchive
    discharge: DischargeArchive
    weather_available_at_cutoff: bool
    discharge_available_at_cutoff: bool


class IceAdvisory(Record):
    same_segment: bool
    report: Evidence


class IceWeatherScenario(Record):
    weather_release_id: str
    scenario_id: str
    weight: int
    calibration_status: str
    known_at: UTC
    weather_lead_hours: int
    valid_until: UTC
    air_temp_min_c: float | None
    air_temp_max_c: float | None
    wind_m_s: float | None
    wind_source_ref: str | None = Field(default=None, exclude_if=lambda value: value is None)
    precip_6h_mean_mm: float | None
    ice_reason: str | None
    source_ref: str


class Hydrometeo(Record):
    scenario_id: str
    revision: str
    as_of: UTC
    segment: str
    segments: list[str]
    weather_forecast: Evidence | None
    weather_reason: str
    discharge_m3s: float | None
    discharge_reason: str
    ice_probability: float | None
    ice_reason: str
    ice_advisories: list[IceAdvisory]
    research: Research | None
    ice_weather_scenarios: list[IceWeatherScenario] = Field(default_factory=list)
    waterway_evidence: list[WaterwayEvidence] = Field(default_factory=list)
    waterway_outcomes: list[WaterwayEvidence] = Field(default_factory=list)


# Schema v1 of the retrospective archive names its two historical basins by
# dataset ID. New archives may address the same series directly by basin.
RESEARCH_ARCHIVE_ALIASES = {"yana": "yana-food-v2", "indigirka": "demo-indigirka-coal-v1"}


def hydrometeo_view(
    bundle: Bundle,
    revision: str,
    as_of: datetime,
    segment: str | None,
    archive: HydroArchive | None = None,
    operating_archive: dict | None = None,
    *,
    basin: str | None = None,
    weather_region: str | None = None,
    operating_scenarios: list[OperatingScenario] | None = None,
    historical: bool = False,
) -> Hydrometeo:
    if as_of < bundle.known_at:
        raise ValueError("scenario_not_yet_available")
    shipment = bundle.shipment
    basin_name = basin or forecast_basin(bundle)
    region = weather_region or basin_name
    paths = [shipment.baseline, *shipment.alternatives, *shipment.contingency_paths]
    if bundle.allocation is not None and bundle.allocation.known_at <= as_of:
        for demand in bundle.allocation.demands:
            lot = demand.shipment
            paths.extend([lot.baseline, *lot.alternatives, *lot.contingency_paths])
    segments = list(
        dict.fromkeys(
            leg.segment
            for path in paths
            for leg in path.legs
            if leg.mode in {"river", "sea"} and leg.operation == "sail"
        )
    )
    if not segments or (segment is not None and segment not in segments):
        raise ValueError("unknown_waterway_segment")
    selected = segment or segments[0]
    ice = [
        IceAdvisory(same_segment=report.segment == selected, report=report)
        for report in known_reports(bundle.evidence, as_of)
        if report.measure == FIRST_FLOATING_ICE and report.period.end > as_of
    ]
    research = None
    series = (
        archive.basins.get(basin_name)
        or archive.basins.get(RESEARCH_ARCHIVE_ALIASES.get(basin_name))
        or archive.basins.get(bundle.id)
    ) if archive else None
    if series is not None:
        cutoff_day = as_of.astimezone(utc_timezone).date()
        weather = series.weather.model_copy(
            update={
                "days": [
                    day
                    for day in series.weather.days
                    if cutoff_day - timedelta(days=7) <= day.day < cutoff_day
                ],
            }
        )
        research = Research(
            archive_id=archive.id,
            coverage=archive.coverage,
            weather=weather,
            discharge=series.discharge.model_copy(
                update={
                    # Preserve the v1 response shape while retiring the old results.
                    "benchmark": [],
                    "recent_values": [
                        reading
                        for reading in series.discharge.recent_values
                        if reading.day < cutoff_day
                    ],
                }
            ),
            weather_available_at_cutoff=weather.source.available_at <= as_of,
            discharge_available_at_cutoff=series.discharge.source.available_at <= as_of,
        )
    weather_summary = weather_evidence(
        bundle, as_of, selected, operating_archive,
        weather_region=region, operating_scenarios=operating_scenarios,
    )
    scenarios = []
    if weather_summary is not None:
        source = operating_scenarios if operating_scenarios is not None else build_operating_scenarios(
            bundle, as_of, operating_archive, weather_region=region,
        )
        for scenario in source:
            if not scenario.weather_release_id or scenario.known_at > as_of:
                continue
            for condition in scenario.conditions:
                if (
                    condition.segment == selected and condition.known_at <= as_of
                    and condition.weather_lead_hours in (24, 48, 72)
                ):
                    scenarios.append(IceWeatherScenario(
                        weather_release_id=scenario.weather_release_id,
                        scenario_id=scenario.scenario_id,
                        weight=scenario.weight,
                        calibration_status=scenario.calibration_status,
                        known_at=condition.known_at,
                        weather_lead_hours=condition.weather_lead_hours,
                        valid_until=condition.validity.end,
                        air_temp_min_c=condition.air_temp_min_c,
                        air_temp_max_c=condition.air_temp_max_c,
                        wind_m_s=condition.wind_m_s,
                        wind_source_ref=condition.wind_source_ref,
                        precip_6h_mean_mm=condition.precip_6h_mean_mm,
                        ice_reason=condition.ice_reason,
                        source_ref=condition.source_ref,
                    ))

    return Hydrometeo(
        scenario_id=bundle.id,
        revision=revision,
        as_of=as_of,
        segment=selected,
        segments=segments,
        weather_forecast=weather_summary,
        weather_reason=(
            weather_summary.quality
            if weather_summary is not None
            else "Нет архивного выпуска прогноза погоды с подтверждённым временем по этому участку."
        ),
        discharge_m3s=None,
        discharge_reason="Нет доступных среднесуточных расходов для этого участка. Архивный пост относится к другой точке бассейна.",
        ice_probability=None,
        ice_reason=(
            "Для оценки нужны даты появления льда и вскрытия по этому участку за несколько независимых сезонов, "
            "архив выпусков прогноза температуры и осадков и проверка качества отдельно по горизонту."
        ),
        ice_advisories=ice,
        research=research,
        ice_weather_scenarios=scenarios,
        waterway_evidence=waterway_evidence(basin_name, as_of) if basin_name else [],
        waterway_outcomes=waterway_outcomes(basin_name, as_of)
        if basin_name and (historical or research is not None)
        else [],
    )

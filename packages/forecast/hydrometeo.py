from datetime import UTC as utc_timezone
from datetime import date, datetime, timedelta
from typing import Literal

from contracts.decision import UTC, Bundle, Evidence, Record

from forecast.evidence import known_reports
from forecast.ice import FIRST_FLOATING_ICE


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


def hydrometeo_view(
    bundle: Bundle,
    revision: str,
    as_of: datetime,
    segment: str | None,
    archive: HydroArchive | None = None,
) -> Hydrometeo:
    if as_of < bundle.known_at:
        raise ValueError("scenario_not_yet_available")
    shipment = bundle.shipment
    paths = [shipment.baseline, *shipment.alternatives]
    if bundle.allocation is not None and bundle.allocation.known_at <= as_of:
        for demand in bundle.allocation.demands:
            paths.extend([demand.shipment.baseline, *demand.shipment.alternatives])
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
    if archive and (basin := archive.basins.get(bundle.id)):
        cutoff_day = as_of.astimezone(utc_timezone).date()
        weather = basin.weather.model_copy(
            update={
                "days": [
                    day
                    for day in basin.weather.days
                    if cutoff_day - timedelta(days=7) <= day.day < cutoff_day
                ],
            }
        )
        research = Research(
            archive_id=archive.id,
            coverage=archive.coverage,
            weather=weather,
            discharge=basin.discharge.model_copy(
                update={
                    "recent_values": [
                        reading
                        for reading in basin.discharge.recent_values
                        if reading.day < cutoff_day
                    ],
                }
            ),
            weather_available_at_cutoff=weather.source.available_at <= as_of,
            discharge_available_at_cutoff=basin.discharge.source.available_at <= as_of,
        )
    return Hydrometeo(
        scenario_id=bundle.id,
        revision=revision,
        as_of=as_of,
        segment=selected,
        segments=segments,
        weather_forecast=None,
        weather_reason="Нет архивного выпуска прогноза погоды с подтверждённым временем по этому участку.",
        discharge_m3s=None,
        discharge_reason="Нет доступных среднесуточных расходов для этого участка. Архивный пост относится к другой точке бассейна.",
        ice_probability=None,
        ice_reason=(
            "Для оценки нужны даты появления льда и вскрытия по этому участку за несколько независимых сезонов, "
            "архив выпусков прогноза температуры и осадков и проверка качества отдельно по горизонту."
        ),
        ice_advisories=ice,
        research=research,
    )

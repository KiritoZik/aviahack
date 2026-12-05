from datetime import datetime, timedelta, timezone

from contracts.decision import (
    Bundle,
    HydroReading,
    ReachSeries,
    StationLevelForecast,
    StationObservation,
)

from forecast.river import forecast


def station_level_forecast(
    bundle: Bundle, as_of: datetime, point: str, revision: str
) -> StationLevelForecast:
    if as_of < bundle.known_at or point not in bundle.points:
        raise ValueError("Срез или пункт недоступен")
    result = StationLevelForecast(point=point, as_of=as_of, revision=revision)
    archive = bundle.station_levels
    if archive is None or point not in archive.gauges:
        return result.model_copy(update={"missing_reason": "no_station_data"})

    gauge = archive.gauges[point]
    tz = timezone(timedelta(hours=archive.local_offset_h))
    today = as_of.astimezone(tz).date()
    readings = [
        HydroReading(
            day=row.day,
            known_at=row.known_at,
            level_cm=row.levels_cm[point],
            depth_cm=None,
            source_ref=row.source_ref,
        )
        for row in archive.bulletins
        if point in row.levels_cm and row.known_at <= as_of and row.day <= today
    ]
    result = result.model_copy(
        update={
            "river": archive.river,
            "gauge": gauge,
            "availability_basis": archive.availability_basis,
            "observation_count": len(readings),
        }
    )
    if not readings:
        return result.model_copy(update={"missing_reason": "no_known_observations"})

    latest = max(readings, key=lambda row: (row.day, row.known_at))
    last_observation = StationObservation(
        day=latest.day,
        known_at=latest.known_at,
        level_cm=latest.level_cm,
        source_ref=latest.source_ref,
    )
    series = ReachSeries(
        segment=f"{archive.river} · гидропост {gauge}",
        gauge=gauge,
        local_offset_h=archive.local_offset_h,
        readings=readings,
    )
    report = next(iter(forecast(series, as_of).reports), None)
    if report is None:
        return result.model_copy(
            update={"latest": last_observation, "missing_reason": "stale_observations"}
        )

    daily = [
        day.model_copy(
            update={
                "change_from_observation_cm": round(
                    day.estimate_cm - last_observation.level_cm, 1
                )
            }
        )
        for day in report.daily or []
    ]
    return result.model_copy(
        update={
            "latest": last_observation,
            "forecast": report.model_copy(update={"daily": daily}),
        }
    )

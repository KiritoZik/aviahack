"""Build attributed hydrometeo extracts and an offline discharge benchmark."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import date, datetime, timedelta
from hashlib import sha256
from math import cos, isfinite, pi, sin
from pathlib import Path
from statistics import mean

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DAY = timedelta(days=1)
BASINS = {
    "yana-food-v2": {
        "station_file": "Yana_Yubileinaya.csv",
        "station_id": "3861",
        "discharge_location": "Яна · Юбилейная",
        "weather_grid": "yana_bar_era5",
        "weather_location": "Бар Яны",
        "train": (1978, 1991),
        "test": (1992, 1999),
    },
    "demo-indigirka-coal-v1": {
        "station_file": "Indigirka_Indigirsky.csv",
        "station_id": "3489",
        "discharge_location": "Индигирка · Индигирский",
        "weather_grid": "indigirka_bar_era5",
        "weather_location": "Бар Индигирки",
        "train": (1993, 2017),
        "test": (2018, 2021),
    },
}


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def observations(path, station_id):
    readings = {}
    for row in rows(path):
        if row["flag"] not in {"A", "P"} or row["discharge_m3s"] in {"", "NA"}:
            continue
        day = date.fromisoformat(row["date"])
        value = float(row["discharge_m3s"])
        if (
            row["station_code"] != station_id
            or not isfinite(value)
            or value < 0
            or day in readings
        ):
            raise ValueError(f"Invalid discharge observation in {path} on {day}")
        readings[day] = (value, row["flag"])
    return readings


def season_samples(approved, years, horizon):
    samples = []
    origins = []
    for year in range(years[0], years[1] + 1):
        start = date(year, 8, 1)
        end = date(year, 9, 15)
        for offset in range((end - start).days + 1):
            day = start + offset * DAY
            target = day + horizon * DAY
            lags = [day - lag * DAY for lag in (1, 2, 4, 8)]
            if target not in approved or any(lag not in approved for lag in lags):
                continue
            calendar_day = date(2001, target.month, target.day).timetuple().tm_yday
            phase = 2 * pi * calendar_day / 365
            samples.append(
                (
                    [*[approved[lag] for lag in lags], sin(phase), cos(phase)],
                    approved[target],
                )
            )
            origins.append(day)
    return origins, samples


def ridge_metrics(approved, train_years, test_years, horizon, *, include_bias=False):
    _, train = season_samples(approved, train_years, horizon)
    test_origins, test = season_samples(approved, test_years, horizon)
    if len(train) < 30 or len({day.year for day in test_origins}) < 3:
        raise ValueError(
            "Insufficient approved observations for chronological evaluation"
        )
    train_matrix = np.asarray([sample[0] for sample in train], dtype=float)
    test_matrix = np.asarray([sample[0] for sample in test], dtype=float)
    truths = np.asarray([sample[1] for sample in test], dtype=float)
    persistence = test_matrix[:, 0].copy()
    train_matrix[:, :4] = np.log1p(train_matrix[:, :4])
    test_matrix[:, :4] = np.log1p(test_matrix[:, :4])
    center = train_matrix.mean(axis=0)
    scale = train_matrix.std(axis=0)
    scale[scale == 0] = 1
    train_matrix = (train_matrix - center) / scale
    target = np.log1p([row[1] for row in train])
    intercept = target.mean()
    penalty = 10 * np.eye(train_matrix.shape[1])
    weights = np.linalg.solve(
        train_matrix.T @ train_matrix + penalty, train_matrix.T @ (target - intercept)
    )
    predicted = np.expm1(
        np.maximum(0, (test_matrix - center) / scale @ weights + intercept)
    )
    ridge_error = predicted - truths
    persistence_error = persistence - truths
    metrics = {
        "horizon_days": horizon,
        "train_pairs": len(train),
        "test_pairs": len(test),
        "test_seasons": sorted({day.year for day in test_origins}),
        "ridge_mae_m3s": round(float(np.abs(ridge_error).mean()), 2),
        "persistence_mae_m3s": round(float(np.abs(persistence_error).mean()), 2),
        "ridge_rmse_m3s": round(float(np.sqrt(np.square(ridge_error).mean())), 2),
        "persistence_rmse_m3s": round(
            float(np.sqrt(np.square(persistence_error).mean())), 2
        ),
    }

    if include_bias:
        metrics["ridge_bias_m3s"] = round(float(ridge_error.mean()), 2)
        metrics["persistence_bias_m3s"] = round(float(persistence_error.mean()), 2)
    return metrics


def discharge_summary(hydro_dir, config, release):
    path = hydro_dir / "originals/arcticgro" / config["station_file"]
    readings = observations(path, config["station_id"])
    approved = {day: value for day, (value, flag) in readings.items() if flag == "A"}
    return {
        "location": config["discharge_location"],
        "station_code": config["station_id"],
        "days": len(readings),
        "approved_days": len(approved),
        "first_day": min(readings).isoformat(),
        "last_day": max(readings).isoformat(),
        "recent_values": [
            {
                "day": day.isoformat(),
                "value_m3s": readings[day][0],
                "flag": readings[day][1],
            }
            for day in sorted(readings)[-7:]
        ],
        "source": {
            "source_ref": release["doi_url"],
            "credit": "The Arctic Great Rivers Observatory, Росгидромет, обработка ArcticFlow",
            "license": "CC BY 4.0",
            "available_at": release["created"],
        },
        "train_years": config["train"],
        "test_years": config["test"],
        "benchmark": [
            ridge_metrics(approved, config["train"], config["test"], h)
            for h in (3, 7, 14)
        ],
    }


def weather_summary(hydro_dir, config, source):
    grid = config["weather_grid"]
    hours = {}
    position = None
    for row in rows(hydro_dir / "meteo_hourly_2026.csv"):
        if row["grid_id"] != grid:
            continue
        time = datetime.fromisoformat(row["time_utc"])
        coords = (float(row["grid_lat"]), float(row["grid_lon"]))
        if time in hours or (position is not None and coords != position):
            raise ValueError(f"Inconsistent ERA5 grid {grid} at {time}")
        hours[time] = row
        position = coords
    days = defaultdict(list)
    for time, row in sorted(hours.items()):
        days[time.date()].append(row)

    def full_day(values, field):
        return (
            [float(row[field]) for row in values]
            if len(values) == 24 and all(row[field] for row in values)
            else []
        )

    aggregates = []
    for day, samples in sorted(days.items()):
        temp = full_day(samples, "temp_air_2m_C")
        rain = full_day(samples, "precip_mm")
        wind = full_day(samples, "wind_10m_m_s")
        aggregates.append(
            {
                "day": day.isoformat(),
                "hours": len(samples),
                "tavg_c": round(mean(temp), 2) if temp else None,
                "precip_mm": round(sum(rain), 2) if rain else None,
                "wind_m_s": round(mean(wind), 2) if wind else None,
            }
        )
    return {
        "location": config["weather_location"],
        "latitude": position[0],
        "longitude": position[1],
        "hours": len(hours),
        "first_day": min(days).isoformat(),
        "last_day": max(days).isoformat(),
        "source": {
            "source_ref": source,
            "credit": "Copernicus Climate Change Service / ECMWF ERA5, Open-Meteo, агрегирование ArcticFlow",
            "license": "CC BY 4.0 (выдача Open-Meteo)",
            "available_at": "2026-12-06T00:00:00Z",
        },
        "days": aggregates,
    }


def build(archive):
    hydro = archive / "03_hydro"
    release = json.loads((hydro / "originals/zenodo.json").read_bytes())
    if release["metadata"]["license"]["id"] != "cc-by-4.0":
        raise ValueError(
            "Review the discharge dataset license before generating extracts"
        )
    sources = {row["source_id"]: row for row in rows(hydro / "sources.csv")}
    station_coverage = list(rows(archive / "08_weather/coverage.csv"))
    contents = {
        "coverage": {
            "weather_stations": len(station_coverage),
            "stations_with_2026": sum(
                int(row["n_days_2026"]) > 0 for row in station_coverage
            ),
            "issued_weather_runs": 0,
            "marine_charts": sum(
                row["format"] == "overview_map_GIF"
                for row in rows(hydro / "ice_charts.csv")
            ),
            "marine_layers": sum(1 for _ in rows(hydro / "ice_vector_layers.csv")),
            "labelled_river_ice_seasons": 0,
            "ice_source_ref": sources["HY11"]["url"],
            "station_source_ref": "https://doi.org/10.7289/V5D21VHZ",
        },
        "basins": {
            scenario_id: {
                "discharge": discharge_summary(hydro, config, release),
                "weather": weather_summary(hydro, config, sources["HY15"]["url"]),
            }
            for scenario_id, config in BASINS.items()
        },
    }
    canonical = json.dumps(
        contents,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return {"id": sha256(canonical.encode()).hexdigest(), **contents}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument(
        "--output", type=Path, default=ROOT / "data/processed/hydrometeo-v1.json"
    )
    args = parser.parse_args()
    result = build(args.archive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()

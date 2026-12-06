"""Build attributed archives of weather and hydrological observations."""

import argparse
import csv
import json
from collections import defaultdict
from datetime import date, datetime
from hashlib import sha256
from math import isfinite
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
# Retain the historical edition's year ranges for v1 archive and API consumers.
BASINS = {
    "yana-food-v2": {
        "station_file": "Yana_Yubileinaya.csv",
        "station_id": "3861",
        "discharge_location": "Яна · Юбилейная",
        "weather_grid": "yana_bar_era5",
        "weather_location": "Бар Яны",
        "train_years": (1978, 1991),
        "test_years": (1992, 1999),
    },
    "demo-indigirka-coal-v1": {
        "station_file": "Indigirka_Indigirsky.csv",
        "station_id": "3489",
        "discharge_location": "Индигирка · Индигирский",
        "weather_grid": "indigirka_bar_era5",
        "weather_location": "Бар Индигирки",
        "train_years": (1993, 2017),
        "test_years": (2018, 2021),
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


def discharge_summary(hydro_dir, config, release):
    path = hydro_dir / "originals/arcticgro" / config["station_file"]
    readings = observations(path, config["station_id"])
    return {
        "location": config["discharge_location"],
        "station_code": config["station_id"],
        "days": len(readings),
        "approved_days": sum(flag == "A" for _, flag in readings.values()),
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
        "train_years": config["train_years"],
        "test_years": config["test_years"],
        "benchmark": [],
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

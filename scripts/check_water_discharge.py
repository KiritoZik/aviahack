"""Reproduce the experimental discharge archive from its local public sources."""

import argparse
import json
from collections import defaultdict
from datetime import date
from hashlib import sha256
from pathlib import Path

from import_hydrometeo import BASINS, build, observations, ridge_metrics, rows, season_samples

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "data/processed/hydrometeo-v1.json"
DEFAULT_OUTPUT = ROOT / "docs/defense/evidence/water-discharge-benchmark.json"
REACH_IDS = {"1399", "1400", "1404", "1405", "1406", "1407"}
COVERAGE_FILES = ("gauge_levels_2026.csv", "channel_soundings_2026.csv", "waterways_2026.csv",
                  "hydroclimate_monthly.csv")


def local_coverage(hydro, discharge_by_river):
    levels = defaultdict(set)
    for row in rows(hydro / "gauge_levels_2026.csv"):
        levels[row["gauge"]].add(date.fromisoformat(row["date"]))
    soundings = defaultdict(dict)
    for row in rows(hydro / "channel_soundings_2026.csv"):
        soundings[row["document_row"]][date.fromisoformat(row["date"])] = row["relation"]
    monthly = defaultdict(set)
    for row in rows(hydro / "hydroclimate_monthly.csv"):
        if row["metric"] == "discharge_monthly_mean":
            monthly[row["station_code"]].add(row["month"])

    reaches = {}
    for row in rows(hydro / "waterways_2026.csv"):
        section = row["document_row"]
        if section not in REACH_IDS:
            continue
        gauge = row["reference_gauge"]
        station, discharge = discharge_by_river[row["waterway"].split(",")[0]]
        local_depth = soundings[section]
        matched = levels[gauge] & local_depth.keys()
        reaches[section] = {
            "reference_gauge": gauge,
            "level_days": len(levels[gauge]),
            "depth_days": len(local_depth),
            "same_day_level_and_depth": {
                relation: sum(local_depth[day] == relation for day in matched)
                for relation in ("reported", "gt")
            },
            "same_river_discharge_station_code": station,
            "same_day_level_depth_and_same_river_discharge": len(matched & discharge.keys()),
            "same_day_level_depth_and_same_river_approved_discharge": sum(
                discharge[day][1] == "A" for day in matched & discharge.keys()
            ),
            "months_with_same_river_pangaea_mean_discharge_and_daily_level_depth": len(
                {day.isoformat()[:7] for day in matched} & monthly[f"RHM_ID{station}"]
            ),
        }
    return {
        "method": "Calendar-day intersection only; counts do not validate location or publication time.",
        "source_sha256": {name: sha256((hydro / name).read_bytes()).hexdigest()
                          for name in COVERAGE_FILES},
        "reaches": reaches,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Local archive root containing 03_hydro")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = build(args.archive)
    serialized = (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    assert serialized == REFERENCE.read_bytes(), "The regenerated offline artifact differs"
    additional = {}
    discharge_by_river = {}
    hydro = args.archive / "03_hydro"
    for scenario_id, config in BASINS.items():
        path = hydro / "originals/arcticgro" / config["station_file"]
        source = observations(path, config["station_id"])
        approved = {day: value for day, (value, flag) in source.items() if flag == "A"}
        recorded = result["basins"][scenario_id]["discharge"]
        river = recorded["location"].split(" · ")[0]
        discharge_by_river[river] = config["station_id"], source
        train_origins, _ = season_samples(approved, config["train"], horizon=3)
        matched_horizons = [
            ridge_metrics(approved, config["train"], config["test"], lead, include_bias=True)
            for lead in (1, 3, 5)
        ]
        for key, value in recorded["benchmark"][0].items():
            assert matched_horizons[1][key] == value
        additional[scenario_id] = {
            "source_sha256": sha256(path.read_bytes()).hexdigest(),
            "observations": {key: value for key, value in recorded.items() if key != "recent_values"},
            "sample_coverage": {
                "missing_days_in_record_span": (max(source) - min(source)).days + 1 - len(source),
                "provisional_days": len(source) - len(approved),
                "train_seasons_at_3_days": sorted({day.year for day in train_origins}),
            },
            "same_algorithm_1_3_5_days": matched_horizons,
        }
    output = {"regenerated_archive_sha256": sha256(serialized).hexdigest(),
              "regenerated_archive_id": result["id"], "basins": additional,
              "local_coverage": local_coverage(hydro, discharge_by_river)}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Исследовательская производная воспроизведена побайтно. Прошли расчёты +1/+3/+5 на тех же хронологических выборках.")


if __name__ == "__main__":
    main()

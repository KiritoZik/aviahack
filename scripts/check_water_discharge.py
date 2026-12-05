"""Reproduce the experimental discharge archive from its local public sources."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

from import_hydrometeo import BASINS, build, observations, ridge_metrics

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "data/processed/hydrometeo-v1.json"
DEFAULT_OUTPUT = ROOT / "docs/defense/evidence/water-discharge-benchmark.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Local archive root containing 03_hydro")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    result = build(args.archive)
    serialized = (json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    assert serialized == REFERENCE.read_bytes(), "The regenerated offline artifact differs"
    additional = {}
    for scenario_id, config in BASINS.items():
        path = args.archive / "03_hydro/originals/arcticgro" / config["station_file"]
        source = observations(path, config["station_id"])
        approved = {day: value for day, (value, flag) in source.items() if flag == "A"}
        recorded = result["basins"][scenario_id]["discharge"]
        matched_horizons = [
            ridge_metrics(approved, config["train"], config["test"], lead, include_bias=True)
            for lead in (1, 3, 5)
        ]
        for key, value in recorded["benchmark"][0].items():
            assert matched_horizons[1][key] == value
        additional[scenario_id] = {
            "source_sha256": sha256(path.read_bytes()).hexdigest(),
            "observations": {key: value for key, value in recorded.items() if key != "recent_values"},
            "same_algorithm_1_3_5_days": matched_horizons,
        }
    output = {"regenerated_archive_sha256": sha256(serialized).hexdigest(),
              "regenerated_archive_id": result["id"], "basins": additional}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Исследовательская производная воспроизведена побайтно. Прошли расчёты +1/+3/+5 на тех же хронологических выборках.")


if __name__ == "__main__":
    main()

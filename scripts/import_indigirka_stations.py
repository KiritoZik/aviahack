#!/usr/bin/env python3
"""Append attributed gauge-level observations to a versioned Indigirka bundle."""

import argparse
import csv
import json
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_BUNDLE = ROOT / "data/synthetic/demo-indigirka-coal-v1.json"
GAUGES = {"belaya-gora": "Белая Гора", "chokurdakh": "Чокурдах"}
RIVER = "Индигирка"
SOURCE_ID = "HY12"


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        yield from csv.DictReader(source)


def build_levels(hydro):
    publications = {row["file"]: row for row in rows(hydro / "north_bulletins.csv")}
    point_by_gauge = {gauge: point for point, gauge in GAUGES.items()}
    observations = {}
    for row in rows(hydro / "gauge_levels_2026.csv"):
        point = point_by_gauge.get(row["gauge"])
        if (
            point is None
            or row["river"] != RIVER
            or row["unit_datum"] != "cm_above_gauge_zero"
        ):
            continue
        measured = date.fromisoformat(row["date"])
        published = datetime.fromisoformat(row["published_local_as_listed"])
        bulletin = publications[row["original_file"]]
        if (
            row["source_id"] != SOURCE_ID
            or bulletin["source_id"] != SOURCE_ID
            or bulletin["published_local_time_as_listed"]
            != published.time().isoformat()
            or date.fromisoformat(bulletin["date"]) != published.date()
            or published.date() < measured
        ):
            raise ValueError(
                f"Inconsistent RЕЧ-22 publication for {row['gauge']} on {measured}"
            )
        known_date = published.date() + timedelta(days=1)
        entry = observations.setdefault(
            measured,
            {
                "day": measured.isoformat(),
                "known_at": f"{known_date.isoformat()}T00:00:00Z",
                "source_ref": bulletin["detail_url"],
                "levels_cm": {},
            },
        )
        if point in entry["levels_cm"] or entry["source_ref"] != bulletin["detail_url"]:
            raise ValueError(
                f"Duplicate measurement or different releases on {measured}"
            )
        entry["levels_cm"][point] = int(row["level"])
    if not observations or set(GAUGES) != {
        point for row in observations.values() for point in row["levels_cm"]
    }:
        raise ValueError("Both Indigirka gauges must have observations")
    return {
        "river": RIVER,
        "local_offset_h": 11,
        "gauges": GAUGES,
        "availability_basis": (
            "ФБУ «Администрация Ленского бассейна», РЕЧ-22. "
            "Часовой пояс карточек публикации не подтверждён. Доступность принята с начала следующих суток UTC. "
            "Даты уровней по местному времени постов (UTC+11)."
        ),
        "bulletins": [row for _, row in sorted(observations.items())],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="directory containing 03_hydro")
    parser.add_argument("--bundle", type=Path, default=DEFAULT_BUNDLE)
    parser.add_argument("--output", type=Path, help="override bundle output path")
    args = parser.parse_args()
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    levels = build_levels(args.archive / "03_hydro")
    if not levels["gauges"].keys() <= bundle["points"].keys():
        raise ValueError("Bundle points do not match the Indigirka posts")
    bundle["station_levels"] = levels
    (args.output or args.bundle).write_text(
        json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()

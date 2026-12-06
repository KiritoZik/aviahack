"""Reproduce a deterministic stress test of ArcticFlow's actual forecast.river.forecast.

From the project root, with the project's Python environment:
    PYTHONPATH=packages python scripts/check_synthetic_yana.py --out /tmp/yana-stress

Reference implementation: KiritoZik/aviahack, ea84c65760870f9d28c64728dd9ee816c9a3112c.
All observations, stations and source identifiers produced here are synthetic. The threshold
is a fixed decision example in centimetres, not an authorization for an actual sailing.
"""
import argparse
import csv
from datetime import UTC, date, datetime, time, timedelta, timezone
from math import sqrt
from pathlib import Path

from contracts.decision import HydroReading, ReachSeries
from forecast.river import forecast

START = date(2026, 6, 1)
DAY = timedelta(days=1)
LOCAL_OFFSET_H = 10
ZONE = timezone(timedelta(hours=LOCAL_OFFSET_H))
N_DAYS = 60
INITIAL_DAYS = 30
LEAD = 3
REQUIRED_CM = 175
SCENARIOS = ("steady", "gradual_fall", "abrupt_drop", "missing_readings")
METHODS = ("persistence", "central", "cautious")


def observation(scenario, index):
    """Paired level/depth use deterministic hypothetical cm values, not fitted coefficients."""
    if scenario == "steady":
        level, depth = 440.0, 188.0
    elif scenario == "abrupt_drop":
        # The drop starts on day index 46. The gauge signal follows one day later.
        level = 460.0 if index < 47 else 419.0
        depth = 193.0 if index < 46 else 154.0
    else:
        # A declining gauge with a modest deterministic cycle; local depth falls more slowly.
        level_cycle = (0, 1, 0, -1, 0, 1, -1)
        depth_cycle = (0, 1, -1, 0, -1)
        level = round(475 - 1.7 * index + level_cycle[index % 7], 1)
        depth = round(221 - 1.15 * index + depth_cycle[index % 5], 1)
        if scenario == "missing_readings" and 38 <= index <= 43:
            # Gauge information still exists; the local depth was not measured.
            depth = None

    day = START + index * DAY
    published = datetime.combine(day, time(12), ZONE).astimezone(UTC)
    return HydroReading(day=day, known_at=published, level_cm=level, depth_cm=depth,
                        source_ref=f"synthetic:{scenario}:{day.isoformat()}")


def evaluate(scenario, readings):
    pairs = []
    for index in range(INITIAL_DAYS, N_DAYS - LEAD):
        origin = readings[index]
        actual = readings[index + LEAD]
        if actual.day - origin.day != LEAD * DAY or actual.known_at <= origin.known_at:
            raise ValueError(f"Нарушена хронология цели {actual.day} для выпуска {origin.day} в {scenario}")
        # There is no future observation anywhere in the object submitted to the real code.
        visible = readings[:index + 1]
        if any(row.known_at > origin.known_at or row.day > origin.day for row in visible):
            raise ValueError(f"Во входе {scenario} есть данные позже выпуска {origin.day}")
        series = ReachSeries(segment=f"synthetic-{scenario}", gauge="synthetic",
                             local_offset_h=LOCAL_OFFSET_H, readings=visible)
        result = forecast(series, origin.known_at)
        pred = result.depths.get(actual.day)
        estimates = {"persistence": origin.depth_cm,
                     "central": None if pred is None else pred.value,
                     "cautious": None if pred is None else pred.lower}
        if actual.depth_cm is None and origin.depth_cm is None:
            status = "missing_origin_and_target"
        elif actual.depth_cm is None:
            status = "missing_target"
        elif origin.depth_cm is None:
            status = "missing_origin"
        elif any(value is None for value in estimates.values()):
            status = "no_common_estimate"
        else:
            status = "scored"
        # The point forecast cannot substitute an unavailable current local sounding.
        if origin.depth_cm is None and pred is not None:
            raise ValueError(f"Получен прогноз {scenario} без исходного промера {origin.day}")
        pairs.append({"source_type": "synthetic", "scenario": scenario,
                      "origin": origin.day, "issued_at": origin.known_at.isoformat(),
                      "target": actual.day, "target_known_at": actual.known_at.isoformat() if actual.depth_cm is not None else "",
                      "lead_days": LEAD, "required_cm": REQUIRED_CM, "common_status": status,
                      "actual_cm": actual.depth_cm,
                      **{method + "_cm": value for method, value in estimates.items()},
                      "calibration_n": None if pred is None else pred.n})
    return pairs


def summarize(scenario, method, pairs):
    common = [p for p in pairs if p["common_status"] == "scored"]
    errors = []
    tp = fp = tn = fn = 0
    for row in common:
        predicted = row[method + "_cm"]
        actual = row["actual_cm"]
        errors.append(predicted - actual)
        hazard = actual < REQUIRED_CM
        warning = predicted < REQUIRED_CM
        if hazard and warning:
            tp += 1
        elif hazard:
            fn += 1
        elif warning:
            fp += 1
        else:
            tn += 1
    n = len(common)
    assert tp + fp + tn + fn == n
    return {"source_type": "synthetic", "scenario": scenario, "method": method,
            "planned_pairs": len(pairs), "common_n": n, "excluded": len(pairs) - n,
            "mae_cm": round(sum(map(abs, errors)) / n, 4) if n else None,
            "rmse_cm": round(sqrt(sum(e * e for e in errors) / n), 4) if n else None,
            "tp_warned_shallow": tp, "fn_missed_shallow": fn,
            "fp_false_warning": fp, "tn_correct_clear": tn}


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True, help="Output directory for three CSV files")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    inputs, pairs, metrics = [], [], []
    for name in SCENARIOS:
        readings = [observation(name, i) for i in range(N_DAYS)]
        for reading in readings:
            inputs.append({"source_type": "synthetic", "scenario": name,
                           "source_ref": reading.source_ref, "day": reading.day,
                           "known_at": reading.known_at.isoformat(), "level_cm": reading.level_cm,
                           "depth_cm": reading.depth_cm})
        scenario_pairs = evaluate(name, readings)
        pairs.extend(scenario_pairs)
        metrics.extend(summarize(name, m, scenario_pairs) for m in METHODS)
    metrics.extend(summarize("all_designed_scenarios", m, pairs) for m in METHODS)
    write_csv(args.out / "synthetic_inputs.csv", inputs)
    write_csv(args.out / "synthetic_pairs.csv", pairs)
    write_csv(args.out / "synthetic_metrics.csv", metrics)


if __name__ == "__main__":
    main()

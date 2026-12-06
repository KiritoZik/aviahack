"""Повторный расчёт пар рабочего прогноза глубины Яны на архиве № 1399.

Из корня репозитория в среде проекта:
    PYTHONPATH=packages python scripts/check_real_yana.py
"""
import argparse
import csv
import hashlib
import json
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from math import isfinite, sqrt
from pathlib import Path
from statistics import mean

from check_water_forecasts import OUTCOMES, ROOT, YANA, YANA_AVAILABILITY, audit_series, load_series

CSV_PATH = Path("docs/defense/evidence/water-walk-forward.csv")
REFERENCE_SHA = "ea84c65760870f9d28c64728dd9ee816c9a3112c"
REFERENCE_CSV_SHA256 = "a0bad7d0d7cd18290671c04e9376c1ad1678fce36938e411c9bda2c16d7d45b1"
CUTOFF = datetime(2026, 9, 1, tzinfo=timezone.utc)
LOCAL_ZONE = timezone(timedelta(hours=10))
SERIES = "yana-depth"
LEAD = 3
THRESHOLD_CM = 175.0
CENTRAL_METHODS = ("persistence_cm", "fixed_trend_cm", "model_cm")


def read_pairs(path):
    with path.open(encoding="utf-8", newline="") as source:
        return [row for row in csv.DictReader(source)
                if row["series"] == SERIES and int(row["lead_days"]) == LEAD]


def replay_verified_pairs(path=ROOT / CSV_PATH):
    """Return newly computed +3 pairs after a field-for-field comparison with the archive."""
    expected = read_pairs(path)
    split(expected)
    _, profiles = load_series()
    reach = next(profile for profile in profiles if profile.key == SERIES)
    pairs, _ = audit_series(reach)
    replayed = [
        {field: "" if value is None else str(value) for field, value in asdict(pair).items()}
        for pair in pairs if pair.lead_days == LEAD
    ]
    if not expected or len(replayed) != len(expected):
        raise ValueError(f"Число пар +{LEAD} не совпало: расчёт {len(replayed)}, архив {len(expected)}")

    archive_by_origin = {row["origin"]: row for row in expected}
    for row in replayed:
        origin = row["origin"]
        archived = archive_by_origin.get(origin)
        if archived is None:
            raise ValueError(f"В архиве отсутствует выпуск от промера {origin}")
        differences = sorted(field for field in row.keys() | archived.keys() if row.get(field) != archived.get(field))
        if differences:
            raise ValueError(f"Выпуск от промера {origin} отличается от архива: {', '.join(differences)}")
    return replayed


def split(rows):
    early, boundary, late = [], [], []
    origins = set()
    for row in rows:
        issued = datetime.fromisoformat(row["issued_at"])
        known = datetime.fromisoformat(row["target_known_at"])
        origin = date.fromisoformat(row["origin"])
        target = date.fromisoformat(row["target"])
        key = (issued, target)
        if issued.tzinfo is None or known.tzinfo is None or known <= issued:
            raise ValueError(f"Нарушена хронология метки: {key}")
        issued_local = issued.astimezone(LOCAL_ZONE).date()
        if not 0 <= (issued_local - origin).days <= 1 or known.astimezone(LOCAL_ZONE).date() < target:
            raise ValueError(f"Нарушена хронология местного промера: {origin}, {key}")
        if target - origin != timedelta(days=LEAD) or origin in origins:
            raise ValueError(f"Ошибочный горизонт или дубль: {key}")
        origins.add(origin)
        if not row["actual_source"] or not row["origin_source"]:
            raise ValueError(f"Нет источника промера: {key}")
        for field in ("actual_cm", *CENTRAL_METHODS, "lower_cm"):
            if field == "lower_cm" and not row[field]:
                continue
            if not isfinite(float(row[field])):
                raise ValueError(f"Неконечное значение {field}: {key}")
        if issued >= CUTOFF:
            late.append(row)
        elif known < CUTOFF:
            early.append(row)
        else:
            boundary.append(row)
    return early, boundary, late


def period(rows):
    def bounds(field):
        values = [row[field] for row in rows]
        return [min(values), max(values)] if values else None
    return {"n": len(rows), "origin_local": bounds("origin"), "issued_utc": bounds("issued_at"),
            "target_local": bounds("target"), "target_known_utc": bounds("target_known_at")}


def error_metrics(rows, field):
    errors = [float(row[field]) - float(row["actual_cm"]) for row in rows]
    return {"MAE_cm": mean(abs(error) for error in errors),
            "RMSE_cm": sqrt(mean(error * error for error in errors))}


def confusion(rows, method):
    tp = fp = tn = fn = 0
    for row in rows:
        hazard = float(row["actual_cm"]) < THRESHOLD_CM
        predicts_hazard = float(row[method]) < THRESHOLD_CM
        if hazard and predicts_hazard:
            tp += 1
        elif hazard:
            fn += 1
        elif predicts_hazard:
            fp += 1
        else:
            tn += 1

    def divide(a, b):
        return round(a / b, 6) if b else None
    return {"TP": tp, "FP": fp, "TN": tn, "FN": fn,
            "actual_hazards": tp + fn, "predicted_hazards": tp + fp,
            "clearances": tn + fn, "n": len(rows),
            "precision": divide(tp, tp + fp), "recall": divide(tp, tp + fn),
            "accuracy": divide(tp + tn, len(rows)), "false_clearance_among_clearances": divide(fn, fn + tn)}


def evaluate(rows):
    if not rows:
        raise ValueError("Нет пар для оценки")
    results = {m: error_metrics(rows, m) for m in CENTRAL_METHODS}
    baseline = results["persistence_cm"]["MAE_cm"]
    for values in results.values():
        mae = values["MAE_cm"]
        values["MAE_gain_cm_vs_persistence"] = baseline - mae
        values["MAE_gain_pct_vs_persistence"] = 100 * (baseline - mae) / baseline if baseline else None
        for k, v in values.items():
            if v is not None:
                values[k] = round(v, 6)
    paired = [row for row in rows if row["lower_cm"] != ""]
    return {"n_point_forecast": len(rows), "point_forecast": results,
            "n_with_cautious_depth": len(paired), "n_cautious_unavailable": len(rows) - len(paired),
            "danger_matrices_on_shared_pairs": {m: confusion(paired, m) for m in (*CENTRAL_METHODS, "lower_cm")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=ROOT / CSV_PATH, help="Архив пар для сверки")
    parser.add_argument("--output", type=Path, help="По умолчанию JSON печатается в stdout")
    args = parser.parse_args()
    rows = replay_verified_pairs(args.csv)
    early, boundary, late = split(rows)
    digest = hashlib.sha256(args.csv.read_bytes()).hexdigest()
    source = args.csv.resolve()
    forecast_code = ROOT / "packages/forecast/river.py"
    report = {
        "method": "Retrospective walk-forward replay with forecast.river.forecast and comparison against archived pairs.",
        "series": SERIES, "horizon_from_origin_observation_days": LEAD,
        "source_csv": str(source.relative_to(ROOT) if source.is_relative_to(ROOT) else source),
        "source_sha256": digest,
        "reference_commit_with_identical_csv": REFERENCE_SHA if digest == REFERENCE_CSV_SHA256 else None,
        "replay_verification": {
            "matching_pairs": len(rows),
            "availability_basis": YANA_AVAILABILITY,
            "chronology": (
                "For every release, forecast outputs from the full operational archive equal those from "
                "inputs clipped to known_at <= issued_at and the local calendar date at release. "
                "Evaluation-only labels stay outside the forecast input, and each scored target was published after its release."
            ),
            "input_and_forecast_sha256": {
                str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in (YANA, OUTCOMES, forecast_code)
            },
        },
        "cutoff_utc": CUTOFF.isoformat(),
        "positive_class": "observed daily depth_cm < 175; equality counts as sufficient",
        "threshold_source": "apps/web/src/water-depth-threshold.json: scenario draft 165 cm + reserve 10 cm",
        "early_only_outcomes_known_strictly_before_cutoff": period(early),
        "excluded_at_boundary_from_split": period(boundary),
        "late_forecasts_issued_on_or_after_cutoff": period(late),
        "late_period": evaluate(late), "season_reference_all_pairs": evaluate(rows),
        "season_dates": period(rows),
        "limitations": [
            "The split is a calendar retrospective within a season previously analysed, not a prospective independent season.",
            "Output pairs are daily point-depth checks at one section. The vessel threshold is a scenario input.",
            "The archived operational formula adapts as past outcomes arrive, including during September. This is not a frozen-weight holdout.",
            "Confusion matrices are conditional on availability of every compared estimate; counts of abstentions are reported separately.",
            "Chronology is checked against the archive's conservative availability timestamps. Exact upstream bulletin release times are unverified.",
        ],
    }
    output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    if args.output is None:
        print(output, end="")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(output, encoding="utf-8")


if __name__ == "__main__":
    main()

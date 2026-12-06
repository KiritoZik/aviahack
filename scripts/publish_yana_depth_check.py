"""Publish the compact portal comparison. Run from the repository root.

    PYTHONPATH=packages python scripts/publish_yana_depth_check.py --check
    PYTHONPATH=packages python scripts/publish_yana_depth_check.py --write
"""
import argparse
import json
from hashlib import sha256
from pathlib import Path

import check_real_yana as archive
import check_synthetic_yana as stress


OUTPUT = Path("apps/web/src/yana-depth-check.json")


def summarize_sources():
    rows = archive.replay_verified_pairs()
    early, crossing, late = archive.split(rows)
    real = archive.evaluate(late)
    bounds = archive.period(late)
    real_methods = real["point_forecast"]
    real_alerts = real["danger_matrices_on_shared_pairs"]["lower_cm"]

    baseline_alerts = real["danger_matrices_on_shared_pairs"]["persistence_cm"]
    pairs = []
    for name in stress.SCENARIOS:
        readings = [stress.observation(name, i) for i in range(stress.N_DAYS)]
        pairs.extend(stress.evaluate(name, readings))
    simulated = {method: stress.summarize("all_designed_scenarios", method, pairs) for method in stress.METHODS}
    sim_alerts = simulated["cautious"]
    missed = [p for p in pairs if p["common_status"] == "scored"
              and p["actual_cm"] < stress.REQUIRED_CM <= p["cautious_cm"]]
    issued = [p["issued_at"][:10] for p in pairs]
    threshold_report = Path("apps/web/src/water-depth-threshold.json")
    archive_threshold = json.loads(threshold_report.read_text(encoding="utf-8"))["threshold"]["required_cm"]
    if not archive_threshold == archive.THRESHOLD_CM == stress.REQUIRED_CM or archive.LEAD != stress.LEAD:
        raise ValueError("Опыты должны использовать один порог и один горизонт.")
    return {
        "threshold_cm": stress.REQUIRED_CM,
        "lead_days_from_origin": stress.LEAD,
        "archive_csv_sha256": sha256(archive.CSV_PATH.read_bytes()).hexdigest(),
        "archive": {
            "target_dates": bounds["target_local"],
            "issue_dates_utc": [d[:10] for d in bounds["issued_utc"]],
            "season_n": len(rows), "season_unknown": sum(row["lower_cm"] == "" for row in rows),
            "early": len(early), "crossing": len(crossing),
            "n": real_alerts["n"], "planned_pairs": len(late),
            "excluded": real["n_cautious_unavailable"],
            "gain_cm": real_methods["model_cm"]["MAE_gain_cm_vs_persistence"],
            "gain_pct": real_methods["model_cm"]["MAE_gain_pct_vs_persistence"],
            "baseline_fn": baseline_alerts["FN"], "baseline_fp": baseline_alerts["FP"],
            "baseline_mae_cm": real_methods["persistence_cm"]["MAE_cm"],
            "central_mae_cm": real_methods["model_cm"]["MAE_cm"],
            "fixed_trend_mae_cm": real_methods["fixed_trend_cm"]["MAE_cm"],
            "correct": real_alerts["TP"] + real_alerts["TN"], "hazards": real_alerts["actual_hazards"],
            "tp": real_alerts["TP"], "fp": real_alerts["FP"],
            "tn": real_alerts["TN"], "fn": real_alerts["FN"],
        },
        "synthetic": {
            "scenarios": list(stress.SCENARIOS), "days_per_series": stress.N_DAYS,
            "issue_dates_utc": [min(issued), max(issued)],
            "missed_origins": [p["origin"].isoformat() for p in missed],
            "n": sim_alerts["common_n"], "planned_pairs": sim_alerts["planned_pairs"],
            "excluded": sim_alerts["excluded"],
            "baseline_mae_cm": simulated["persistence"]["mae_cm"],
            "central_mae_cm": simulated["central"]["mae_cm"],
            "correct": sim_alerts["tp_warned_shallow"] + sim_alerts["tn_correct_clear"],
            "hazards": sim_alerts["tp_warned_shallow"] + sim_alerts["fn_missed_shallow"],
            "tp": sim_alerts["tp_warned_shallow"], "fp": sim_alerts["fp_false_warning"],
            "tn": sim_alerts["tn_correct_clear"], "fn": sim_alerts["fn_missed_shallow"],
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    content = json.dumps(summarize_sources(), ensure_ascii=False, indent=2) + "\n"
    if args.write:
        OUTPUT.write_text(content, encoding="utf-8")
    elif OUTPUT.read_text(encoding="utf-8") != content:
        parser.exit(1, "Отчёт изменился; проверьте входы и повторите с --write.\n")


if __name__ == "__main__":
    main()

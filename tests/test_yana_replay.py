import csv
import json
import os
import subprocess
import sys
import unittest
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from contracts.decision import ReachSeries
from forecast.river import forecast
from scripts import check_synthetic_yana as synthetic


ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/defense/evidence"
ARCHIVE = EVIDENCE / "water-walk-forward.csv"


def run_script(name, cwd, *args):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / name), *map(str, args)],
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(ROOT / "packages")},
        text=True,
        capture_output=True,
        check=False,
    )


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(csv.DictReader(source))


class RealYanaReplayTest(unittest.TestCase):
    def test_archive_replay_preserves_publication_cutoff_and_metrics(self):
        with TemporaryDirectory() as workdir:
            output = Path(workdir) / "report" / "real_holdout.json"
            result = run_script("check_real_yana.py", workdir, "--output", output)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(output.read_bytes(), (EVIDENCE / "yana/real_holdout.json").read_bytes())
            report = json.loads(output.read_text(encoding="utf-8"))

        self.assertEqual(report["replay_verification"]["matching_pairs"], 48)
        early = report["early_only_outcomes_known_strictly_before_cutoff"]
        boundary = report["excluded_at_boundary_from_split"]
        late = report["late_forecasts_issued_on_or_after_cutoff"]
        self.assertEqual((early["n"], boundary["n"], late["n"]), (21, 2, 25))
        self.assertEqual(boundary["target_known_utc"], ["2026-09-01 00:00:00+00:00", "2026-09-02 00:00:00+00:00"])
        self.assertEqual(late["target_local"], ["2026-09-03", "2026-09-27"])
        late_metrics = report["late_period"]
        self.assertEqual(late_metrics["point_forecast"]["model_cm"]["MAE_gain_pct_vs_persistence"], 7.311688)
        self.assertEqual(late_metrics["point_forecast"]["fixed_trend_cm"]["MAE_cm"], 21.66)
        cautious = late_metrics["danger_matrices_on_shared_pairs"]["lower_cm"]
        self.assertEqual([cautious[key] for key in ("TP", "FP", "TN", "FN")], [9, 5, 11, 0])
        self.assertEqual(report["season_reference_all_pairs"]["n_cautious_unavailable"], 8)

    def test_archive_rejects_timestamp_available_at_origin_and_tampered_forecast(self):
        rows = [row for row in read_csv(ARCHIVE) if row["series"] == "yana-depth" and row["lead_days"] == "3"]
        with TemporaryDirectory() as workdir:
            archive = Path(workdir) / "tampered.csv"
            for field, value, reason in (
                ("target_known_at", rows[0]["issued_at"], "Нарушена хронология"),
                ("model_cm", "999.0", "model_cm"),
            ):
                with self.subTest(field=field):
                    with archive.open("w", encoding="utf-8", newline="") as out:
                        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
                        writer.writeheader()
                        writer.writerow({**rows[0], field: value})
                        writer.writerows(rows[1:])
                    result = run_script("check_real_yana.py", workdir, "--csv", archive)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(reason, result.stderr)
                    self.assertEqual(result.stdout, "")


class SyntheticYanaReplayTest(unittest.TestCase):
    def test_forecast_calibration_only_reads_target_from_publication_instant(self):
        readings = [synthetic.observation("steady", i) for i in range(60)]
        issue = readings[30].known_at
        publication = issue + timedelta(seconds=1)
        readings[16] = readings[16].model_copy(update={"known_at": publication})
        series = ReachSeries(segment="synthetic-steady", gauge="synthetic", local_offset_h=10, readings=readings)
        forecast_day = date(2026, 7, 4)
        past_origin = date(2026, 6, 14)

        self.assertNotIn(past_origin, forecast(series, issue).depths[forecast_day].errors_by_origin)
        self.assertIn(past_origin, forecast(series, publication).depths[forecast_day].errors_by_origin)

    def test_stress_test_preserves_unknowns_and_explains_missed_warnings(self):
        with TemporaryDirectory() as workdir:
            result = run_script("check_synthetic_yana.py", workdir, "--out", workdir)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ("synthetic_inputs.csv", "synthetic_pairs.csv", "synthetic_metrics.csv"):
                with self.subTest(name=name):
                    self.assertEqual((Path(workdir) / name).read_bytes(), (EVIDENCE / "yana" / name).read_bytes())
            inputs = read_csv(Path(workdir) / "synthetic_inputs.csv")
            pairs = read_csv(Path(workdir) / "synthetic_pairs.csv")
            metrics = read_csv(Path(workdir) / "synthetic_metrics.csv")

        self.assertEqual(Counter(row["scenario"] for row in inputs),
                         {"steady": 60, "gradual_fall": 60, "abrupt_drop": 60, "missing_readings": 60})
        cautious = next(row for row in metrics if row["scenario"] == "all_designed_scenarios" and row["method"] == "cautious")
        self.assertEqual([int(cautious[key]) for key in ("planned_pairs", "common_n", "tp_warned_shallow", "fn_missed_shallow")],
                         [108, 99, 43, 3])
        self.assertEqual(Counter(row["common_status"] for row in pairs),
                         {"scored": 99, "missing_origin": 3, "missing_target": 3, "missing_origin_and_target": 3})
        misses = []
        for row in pairs:
            self.assertEqual(date.fromisoformat(row["target"]) - date.fromisoformat(row["origin"]), timedelta(days=3))
            if row["target_known_at"]:
                self.assertGreater(datetime.fromisoformat(row["target_known_at"]), datetime.fromisoformat(row["issued_at"]))
            if row["common_status"] in {"missing_origin", "missing_origin_and_target"}:
                self.assertEqual((row["central_cm"], row["cautious_cm"]), ("", ""))
            if row["common_status"] == "scored" and float(row["actual_cm"]) < 175 <= float(row["cautious_cm"]):
                misses.append((row["origin"], row["target"], row["scenario"], row["actual_cm"], row["cautious_cm"]))
        self.assertEqual(misses, [
            ("2026-07-14", "2026-07-17", "abrupt_drop", "154.0", "193.0"),
            ("2026-07-15", "2026-07-18", "abrupt_drop", "154.0", "193.0"),
            ("2026-07-16", "2026-07-19", "abrupt_drop", "154.0", "193.0"),
        ])

    def test_exact_threshold_is_sufficient_and_missing_data_does_not_count(self):
        rows = [
            {"common_status": "scored", "actual_cm": 175, "cautious_cm": 175},
            {"common_status": "scored", "actual_cm": 174.9, "cautious_cm": 175},
            {"common_status": "scored", "actual_cm": 175, "cautious_cm": 174.9},
            {"common_status": "missing_target", "actual_cm": None, "cautious_cm": 175},
        ]
        metrics = synthetic.summarize("threshold", "cautious", rows)
        self.assertEqual((metrics["common_n"], metrics["excluded"]), (3, 1))
        self.assertEqual([metrics[k] for k in ("tp_warned_shallow", "fn_missed_shallow",
                                             "fp_false_warning", "tn_correct_clear")], [0, 1, 1, 1])

    def test_trial_rejects_rows_with_future_publication_in_forecast_inputs(self):
        readings = [synthetic.observation("steady", i) for i in range(60)]
        readings[29] = readings[29].model_copy(update={"known_at": readings[31].known_at})
        with self.assertRaisesRegex(ValueError, "позже выпуска"):
            synthetic.evaluate("steady", readings)

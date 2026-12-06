import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "data/processed/water-quality-v1.json"
DEPTH_THRESHOLD = ROOT / "apps/web/src/water-depth-threshold.json"


class DepthThresholdPublicationTests(unittest.TestCase):
    def test_replays_the_main_ship_threshold_on_shared_yana_dates(self):
        with TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / DEPTH_THRESHOLD.name
            result = subprocess.run(
                [sys.executable, "scripts/check_water_forecasts.py", "--output", temp_dir,
                 "--no-plots", "--threshold-output", str(output)],
                cwd=ROOT, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(output.read_text())
            self.assertEqual(output.read_bytes(), DEPTH_THRESHOLD.read_bytes())

        threshold = report["threshold"]
        self.assertEqual(threshold["source"], "data/synthetic/yana-food-v2.json")
        self.assertEqual(threshold["path_id"], "yana-main")
        self.assertEqual((threshold["load_kg"], threshold["draft_cm"], threshold["margin_cm"],
                          threshold["required_cm"]), (8000, 165, 10, 175))

        for row, expected in zip(report["horizons"], [
            (1, 43, 4, 8, 7, (1, 35, 2, 8), (2, 37, 1, 6), (1, 36, 1, 7)),
            (3, 40, 7, 8, 9, (0, 26, 5, 14), (4, 34, 1, 6), (2, 32, 1, 8)),
            (5, 31, 12, 12, 10, (1, 13, 9, 18), (6, 26, 1, 5), (6, 26, 1, 5)),
        ], strict=True):
            with self.subTest(horizon=row["lead_days"]):
                counts = (row["lead_days"], row["checked"], row["missing_pair"],
                          row["missing_adjustment"], row["actual_below"])
                self.assertEqual(counts, expected[:5])
                for method, (allow_errors, allows, restrict_errors, restrictions) in zip(
                    ("adjusted", "persistence", "center"), expected[5:], strict=True,
                ):
                    metrics = row[method]
                    self.assertEqual(metrics["false_clearance"],
                                     {"numerator": allow_errors, "denominator": allows})
                    self.assertEqual(metrics["false_restriction"],
                                     {"numerator": restrict_errors, "denominator": restrictions})


class WaterQualityApiTests(unittest.TestCase):
    def test_quality_reports_the_same_pairs_for_model_and_persistence(self):
        from arcticflow.api.main import app

        with patch.dict(os.environ, {"ARCTICFLOW_WATER_QUALITY_PATH": str(QUALITY)}):
            response = TestClient(app).get("/api/v1/water-quality")

        self.assertEqual(response.status_code, 200, response.text)
        report = response.json()
        self.assertEqual(report["method_version"], "river-adaptive-trend-v1")
        series = {row["id"]: row for row in report["series"]}
        self.assertEqual(set(series), {"yana-depth", "yana-level", "belaya-gora", "chokurdakh"})
        depth = series["yana-depth"]
        self.assertEqual(depth["quantity"], "depth_cm")
        self.assertTrue(depth["source_ref"].startswith("https://www.albvvp.ru/"))
        self.assertEqual([row["lead_days"] for row in depth["horizons"]], [1, 3, 5])
        self.assertEqual([row["n"] for row in depth["horizons"]], [51, 48, 43])
        self.assertEqual([row["lower_n"] for row in depth["horizons"]], [43, 40, 31])
        self.assertEqual([row["lower_covered"] for row in depth["horizons"]], [34, 29, 22])
        self.assertEqual(depth["horizons"][1]["mae_cm"], 27.2646)
        self.assertEqual(depth["horizons"][1]["target_end"], "2026-09-27")
        self.assertGreater(depth["horizons"][1]["lower_start"], depth["horizons"][1]["target_start"])
        self.assertTrue(all(row["lower_n"] == 0 for row in series["chokurdakh"]["horizons"]))

    def test_missing_quality_archive_has_a_specific_recoverable_error(self):
        from arcticflow.api.main import app

        with TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / QUALITY.name
            with patch.dict(os.environ, {"ARCTICFLOW_WATER_QUALITY_PATH": str(path)}):
                response = TestClient(app).get("/api/v1/water-quality")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "water_quality_unavailable"})

import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
QUALITY = ROOT / "data/processed/water-quality-v1.json"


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

import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


class YanaDepthPublicationTest(unittest.TestCase):
    def test_site_statistics_match_archive_and_synthetic_replay(self):
        result = subprocess.run(
            [sys.executable, "scripts/publish_yana_depth_check.py", "--check"],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": str(ROOT / "packages")},
            text=True, capture_output=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_point_errors_and_threshold_decisions_have_distinct_denominators(self):
        report = json.loads((ROOT / "apps/web/src/yana-depth-check.json").read_text())
        archive = report["archive"]
        self.assertEqual(archive["issue_dates_utc"], ["2026-09-01", "2026-09-25"])
        self.assertEqual(archive["target_dates"], ["2026-09-03", "2026-09-27"])
        self.assertEqual((archive["early"], archive["crossing"], archive["planned_pairs"]), (21, 2, 25))
        self.assertEqual(archive["gain_cm"], 2.252)
        self.assertAlmostEqual(archive["gain_pct"], 7.311688)
        self.assertEqual((archive["baseline_fn"], archive["baseline_fp"]), (4, 1))
        self.assertEqual(archive["season_unknown"], 8)
        stress = report["synthetic"]
        self.assertEqual(stress["issue_dates_utc"], ["2026-07-01", "2026-07-27"])
        self.assertEqual(stress["missed_origins"], ["2026-07-14", "2026-07-15", "2026-07-16"])
        for result, expected in ((archive, (9, 5, 0, 11)), (stress, (43, 5, 3, 48))):
            cells = tuple(result[key] for key in ("tp", "fp", "fn", "tn"))
            self.assertEqual(cells, expected)
            self.assertEqual(sum(cells), result["n"])
            self.assertEqual(result["n"] + result["excluded"], result["planned_pairs"])

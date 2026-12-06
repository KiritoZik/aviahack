from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest


ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "scripts/verify_defense_plans.py"
EVIDENCE = ROOT / "docs/defense/evidence"
ARTIFACTS = ("plans-inputs.json.gz", "plans-experiments.json", "plans-control-matrices.csv")


class DefensePlansEvidenceTests(unittest.TestCase):
    def run_generator(self, *args):
        return subprocess.run(
            [sys.executable, str(GENERATOR), *args],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": os.pathsep.join(("apps/api", "packages"))},
            capture_output=True,
            text=True,
        )

    def assert_success(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_checked_in_bundle_reproduces_byte_for_byte(self):
        self.assert_success(self.run_generator("--check"))
        with TemporaryDirectory() as work:
            self.assert_success(self.run_generator("--output", work))
            for name in ARTIFACTS:
                with self.subTest(artifact=name):
                    self.assertEqual((Path(work) / name).read_bytes(), (EVIDENCE / name).read_bytes())

    def test_calculation_fingerprint_identifies_sources(self):
        report = json.loads((EVIDENCE / "plans-experiments.json").read_bytes())
        manifest = report["calculation_sources_sha256"]
        for path in (
            "scripts/verify_defense_plans.py",
            "apps/api/requirements.lock",
            "apps/api/arcticflow/monitoring/carrier_replay.py",
            "packages/contracts/event_replan.py",
            "packages/forecast/operating.py",
            "packages/logistics/routing/event_replan.py",
        ):
            self.assertIn(path, manifest)
        for path, digest in manifest.items():
            with self.subTest(source=path):
                self.assertEqual(digest, sha256((ROOT / path).read_bytes()).hexdigest())
        canonical = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        self.assertEqual(report["calculation_sha256"], sha256(canonical.encode()).hexdigest())

    def test_check_rejects_changed_control_cost_without_overwriting(self):
        with TemporaryDirectory() as work:
            directory = Path(work)
            for name in ARTIFACTS:
                copyfile(EVIDENCE / name, directory / name)
            target = directory / "plans-experiments.json"
            report = json.loads(target.read_bytes())
            control = report["experiments"]["01-control-104"]["result"]["plans"][0]
            self.assertEqual(control["direct_cost_rub"], 169000)
            control["direct_cost_rub"] += 1
            changed = (json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode()
            target.write_bytes(changed)

            result = self.run_generator("--check", "--output", work)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(f"Evidence is out of date: {target}", result.stderr)
            self.assertEqual(target.read_bytes(), changed)

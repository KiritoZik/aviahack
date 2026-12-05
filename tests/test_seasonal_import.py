"""Archived facts used by the road and ice controls."""

import json
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EDITION = ROOT / "data/processed/seasonal-evidence-v1.json"


class SeasonalEditionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = json.loads(EDITION.read_text())["records"]
        cls.by_id = {row["record_id"]: row for row in cls.records}

    def test_orders_retain_effective_date_separately_from_availability(self):
        for key, document, known_at, mass in (
            ("WR10", "2026-11-27", "2026-12-01T00:00:00Z", 10_000),
            ("WR20", "2026-12-04", "2026-12-05T00:00:00Z", 20_000),
        ):
            with self.subTest(key=key):
                row = self.by_id[key]
                self.assertEqual(row["document_date"], document)
                self.assertEqual(row["known_at"], known_at)
                self.assertEqual(row["value"], mass)
                self.assertEqual(row["unit"], "кг")
                self.assertEqual(row["section_id"], "ust-kuiga-kazachye-km-0-94")
                self.assertEqual(row["state"], "open")
                self.assertIsNone(row["validity"]["end"])
                self.assertEqual(row["coverage"]["minimum_vehicle_spacing_m"], 70)
                self.assertEqual(row["artifact_kind"], "original_signed_pdf")

    def test_road_scope_preserves_independent_sections_and_boundary_conflict(self):
        closure = self.by_id["WRCLOSE"]
        later_summary = self.by_id["OP33-deputatsky-uyandi"]
        self.assertEqual(closure["section_id"], later_summary["section_id"])
        self.assertEqual((closure["state"], later_summary["state"]), ("closed", "ambiguous"))
        self.assertTrue(closure["coverage"]["boundaries_conflict"])
        pdf, article = closure["coverage"]["boundaries"]
        self.assertEqual((pdf["start_m"], pdf["end_m"]), (223180, 272180))
        self.assertEqual((article["start_m"], article["end_m"]), (223342, 273000))
        self.assertEqual(self.by_id["OP33-kazachye-kresty"]["value"], 20_000)
        self.assertEqual(self.by_id["OP33-kresty-ust-yansk"]["value"], 10_000)
        same_endpoints = [self.by_id[record_id] for record_id in ("OP10-22", "OP10-54")]
        self.assertEqual(len({row["segment"] for row in same_endpoints}), 1)
        self.assertEqual(len({row["section_id"] for row in same_endpoints}), 2)
        self.assertTrue(all(row["state"] == "planned" for row in same_endpoints))
        chokurdakh_approach = self.by_id["OP10-33"]
        self.assertEqual(chokurdakh_approach["section_id"], "olenegorsk-chokurdakh")
        self.assertEqual(chokurdakh_approach["authority"], "indicative_schedule")

    def test_ice_editions_retain_local_calendar_window_and_extract_provenance(self):
        september = self.by_id["ICE5831339"]
        self.assertEqual(september["measure"], "stable_ice_onset")
        self.assertEqual(september["known_at"], "2026-09-25T00:00:00Z")
        self.assertEqual(september["coverage"]["scope"], "river_reach")
        self.assertEqual(september["coverage"]["expected_local_start"], "2026-10-05")
        self.assertEqual(september["coverage"]["expected_local_end_inclusive"], "2026-10-09")
        before, after = (self.by_id[record_id] for record_id in ("ICE5764236Y", "ICE5765445"))
        self.assertEqual(before["section_id"], after["section_id"])
        self.assertEqual(before["measure"], after["measure"])
        self.assertEqual(after["measure"], "spring_breakup")
        self.assertEqual((before["value"], after["value"]), ("28.05–29.05", "29.05–30.05"))
        self.assertEqual(after["known_at"], "2026-05-30T00:00:00Z")
        for record in (september, before, after):
            self.assertEqual(record["artifact_kind"], "verified_structured_extract")
            self.assertEqual(record["coverage"]["html_http_status_in_bundle"], 503)
            self.assertEqual(record["sha256"], record["artifacts"][0]["sha256"])
            self.assertIsNone(record["retrieved_at"])

    def test_import_rejects_source_bytes_that_disagree_with_manifest(self):
        import hashlib
        import runpy
        from unittest.mock import patch
        import sys

        script_dir = ROOT / "scripts"
        with patch.object(sys, "path", [str(script_dir), *sys.path]):
            bundle_type = runpy.run_path(str(script_dir / "import_seasonal_evidence.py"))["Bundle"]
        original = b"record_id\nexample\n"
        with tempfile.TemporaryDirectory() as temp_dir:
            directory = Path(temp_dir)
            manifest = hashlib.sha256(original).hexdigest() + "  source_events.csv\n"
            (directory / "SHA256SUMS.txt").write_text(manifest)
            file = directory / "source_events.csv"
            file.write_bytes(original)
            bundle = bundle_type(directory)
            self.assertEqual(bundle.rows("source_events.csv"), [{"record_id": "example"}])
            file.write_bytes(original + b"bad\n")
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                bundle.rows("source_events.csv")

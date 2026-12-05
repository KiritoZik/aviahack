import io
import json
import shutil
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from arcticflow.monitoring import seed
from arcticflow.monitoring.catalog import (
    bundles,
    outcomes,
    release_query,
    releases,
    revisions,
    scenarios,
)
from sqlalchemy import create_engine, func, select
from sqlalchemy.exc import IntegrityError

ROOT = Path(__file__).resolve().parents[1]
SID = "demo-indigirka-coal-v1"


class DataReleaseTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        directory = Path(temporary.name)
        self.catalog_path = directory / "catalog.json"
        for path in (ROOT / "data/synthetic").glob("*.json"):
            shutil.copyfile(path, directory / path.name)
        self.engine = create_engine(f"sqlite+pysqlite:///{directory / 'test.sqlite3'}")
        self.addCleanup(self.engine.dispose)
        self.bundle_path = directory / f"{SID}.json"
        self.outcomes_path = directory / f"{SID}.outcomes.json"

    def load(self):
        with redirect_stdout(io.StringIO()):
            seed.load(self.catalog_path, self.engine)

    def release(self, revision=None, include_outcomes=True):
        with self.engine.connect() as connection:
            query = release_query(SID, revision, include_outcomes)
            return connection.execute(query).mappings().one()

    def count_revisions(self):
        with self.engine.connect() as connection:
            return connection.scalar(
                select(func.count())
                .select_from(revisions)
                .where(revisions.c.scenario_id == SID)
            )

    def update_payload(self, path, key, value, is_list=False):
        payload = json.loads(path.read_text(encoding="utf-8"))
        record = payload[0] if is_list else payload
        record[key] = value
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_existing_database_archives_its_inputs_before_publishing_changes(self):
        entries, packages = seed.load_packages(self.catalog_path)
        previous = packages[SID]
        scenarios.metadata.create_all(
            self.engine, tables=[scenarios, bundles, outcomes, releases]
        )
        with self.engine.begin() as connection:
            connection.execute(scenarios.insert().values(**entries[SID]))
            connection.execute(
                bundles.insert().values(id=SID, payload=previous["bundle"])
            )
            connection.execute(
                outcomes.insert().values(id=SID, payload=previous["outcomes"])
            )
            connection.execute(releases.insert().values(id=SID))

        self.update_payload(
            self.outcomes_path, "quality", "Уточнённая атрибуция", is_list=True
        )
        raw_bundle = json.loads(self.bundle_path.read_text(encoding="utf-8"))
        allocation = {
            "known_at": raw_bundle["known_at"],
            "resource_id": raw_bundle["resources"][0]["id"],
            "source_ref": "Учебный сценарий",
            "demands": [
                {
                    "shipment": raw_bundle["shipment"],
                    "cargo_label": "Уголь",
                    "planned_kg": 0,
                }
            ],
        }
        allocation_path = self.bundle_path.with_name(f"{SID}.allocation.json")
        allocation_path.write_text(json.dumps(allocation), encoding="utf-8")

        scenarios.metadata.create_all(self.engine)
        self.load()
        current = self.release()
        self.assertEqual(current["outcomes"][0]["quality"], "Уточнённая атрибуция")
        self.assertEqual(
            current["bundle"]["allocation"]["source_ref"], "Учебный сценарий"
        )
        with self.engine.connect() as connection:
            old_digest = connection.scalar(
                select(revisions.c.digest).where(
                    revisions.c.scenario_id == SID,
                    revisions.c.digest != current["digest"],
                )
            )
        old = self.release(old_digest)
        self.assertEqual(old["bundle"], previous["bundle"])
        self.assertEqual(old["outcomes"], previous["outcomes"])
        self.assertNotIn("outcomes", self.release(include_outcomes=False))

        self.load()
        self.assertEqual(self.count_revisions(), 2)
        self.assertEqual(self.release()["digest"], current["digest"])

    def test_invalid_or_incomplete_packages_leave_the_active_revision_available(self):
        scenarios.metadata.create_all(self.engine)
        self.load()
        before = self.release()
        self.outcomes_path.unlink()
        with self.assertRaisesRegex(ValueError, "requires both"):
            self.load()
        self.assertEqual(self.release(), before)
        self.assertEqual(self.count_revisions(), 1)

    def test_write_failure_rolls_back_revisions_and_active_mirrors(self):
        scenarios.metadata.create_all(self.engine)
        self.load()
        before = self.release()
        with self.engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TRIGGER reject_outcomes BEFORE UPDATE ON evaluation_evidence "
                "BEGIN SELECT RAISE(ABORT, 'outcomes write failed'); END;"
            )
        self.update_payload(self.bundle_path, "known_at", "2026-09-20T00:00:00Z")
        self.update_payload(
            self.outcomes_path, "quality", "Уточнённая атрибуция", is_list=True
        )
        with self.assertRaisesRegex(IntegrityError, "outcomes write failed"):
            self.load()
        self.assertEqual(self.count_revisions(), 1)
        self.assertEqual(self.release(), before)
        with self.engine.connect() as connection:
            active_bundle = connection.scalar(
                select(bundles.c.payload).where(bundles.c.id == SID)
            )
        self.assertEqual(active_bundle, before["bundle"])

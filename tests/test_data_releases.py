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

    def test_imported_document_enqueues_after_publication_and_replay_is_idempotent(self):
        from arcticflow.monitoring import carrier_ledger as ledger
        scenarios.metadata.create_all(self.engine)
        self.load()
        raw = json.loads(self.bundle_path.read_text())
        doc = next(d for d in raw["receipts"] if d["kind"] == "final")
        new = {**doc, "act_id": "Проверка времени нового документа", "kg": 1000,
               "occurred_at": "2026-09-22T11:00:00Z", "known_at": "2026-09-23T12:00:00Z"}
        raw["receipts"].append(new)
        self.bundle_path.write_text(json.dumps(raw))
        self.load()
        self.load()
        with self.engine.connect() as conn:
            ids = conn.scalars(select(ledger.jobs.c.snapshot_id)).all()
            self.assertEqual(len(ids), 1)
            snap = ledger.read_record(conn, "snapshot", ids[0])
            self.assertEqual((snap["as_of"], snap["scenario_id"]), (new["known_at"], SID))
            self.assertIn(new["act_id"], [d["act_id"] for d in snap["after_input"]["receipts"]])

    def test_new_complete_weather_issue_enqueues_region_at_last_availability(self):
        from unittest.mock import patch
        from arcticflow.monitoring import carrier_ledger as ledger
        from forecast.operating import get_operating_archive
        import os
        scenarios.metadata.create_all(self.engine)
        complete = get_operating_archive()
        release = "gefs-2026092200"
        old = [r for r in complete["records"] if r["release_id"] != release]
        new = [r for r in complete["records"] if r["release_id"] == release]
        self.assertEqual(len(new), 15)
        local = self.catalog_path.parent / "prepared"
        local.mkdir()
        # Separate prepared files also exercise processes which have an archive cache.
        def publish(rows, name):
            file = local / name
            file.write_text(json.dumps(dict(complete, records=rows)))
            with patch.dict(os.environ, {"ARCTICFLOW_GEFS_PATH": str(file)}):
                self.load()
        publish(old, "old.json")
        publish(old + new[:-1], "partial.json")
        with self.engine.connect() as conn:
            self.assertFalse(conn.scalars(select(ledger.jobs.c.id)).first())
        publish(old + new, "new.json")
        publish(old + new, "unchanged.json")
        with self.engine.connect() as conn:
            snaps = [ledger.read_record(conn, "snapshot", sid) for sid in conn.scalars(select(ledger.jobs.c.snapshot_id))]
            self.assertEqual({s["scenario_id"] for s in snaps}, {"yana-food-v2", SID})
            self.assertEqual(len(snaps), 2)
            self.assertEqual({s["as_of"] for s in snaps}, {max(r["known_at"] for r in new)})
            self.assertEqual({sc["weather_release_id"] for s in snaps for sc in s["after_input"]["scenarios"]}, {release})

    def test_weather_coverage_correction_reschedules_even_when_grib_is_unchanged(self):
        import os
        from unittest.mock import patch
        from arcticflow.monitoring import carrier_ledger as ledger
        from forecast.operating import get_operating_archive

        scenarios.metadata.create_all(self.engine)
        original = get_operating_archive()
        directory = self.catalog_path.parent / "forecast"
        directory.mkdir()
        file = directory / "gefs.json"
        updated = json.loads(json.dumps(original))
        record = next(r for r in updated["records"] if r["release_id"] == "gefs-2026092200"
                      and r["member"] == "c00" and r["lead_hours"] == 24)
        record["valid_to"] = "2026-09-23T01:00:00Z"
        with patch.dict(os.environ, {"ARCTICFLOW_GEFS_PATH": str(file)}):
            file.write_text(json.dumps(original))
            self.load()
            file.write_text(json.dumps(updated))
            self.load()
            self.load()
        with self.engine.connect() as conn:
            snapshots = [ledger.read_record(conn, "snapshot", sid)
                         for sid in conn.scalars(select(ledger.jobs.c.snapshot_id))]
            self.assertEqual(len(snapshots), 2)
            self.assertEqual({s["scenario_id"] for s in snapshots}, {"yana-food-v2", SID})
            self.assertTrue(all(any(
                c["validity"]["end"] == record["valid_to"] for s in snap["after_input"]["scenarios"]
                for c in s["conditions"] if c.get("weather_lead_hours") == 24
            ) for snap in snapshots))

    def test_later_outcome_release_preserves_decision_revision(self):
        from arcticflow.monitoring.catalog import outcome_revisions
        scenarios.metadata.create_all(self.engine)
        self.load()
        before = self.release(include_outcomes=False)["digest"]
        with self.engine.connect() as conn:
            first = conn.scalar(select(outcomes.c.revision).where(outcomes.c.id == SID))
        self.update_payload(self.outcomes_path, "quality", "Опубликован поздний исход", is_list=True)
        self.load()
        self.assertEqual(self.release(include_outcomes=False)["digest"], before)
        with self.engine.connect() as conn:
            current = conn.scalar(select(outcomes.c.revision).where(outcomes.c.id == SID))
            old = conn.scalar(select(outcome_revisions.c.payload).where(
                outcome_revisions.c.digest == first, outcome_revisions.c.scenario_id == SID))
        self.assertNotEqual(first, current)
        self.assertNotEqual(old[0]["quality"], "Опубликован поздний исход")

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

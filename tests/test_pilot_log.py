import asyncio
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from sqlalchemy import create_engine


async def request(app, method, path, *, query=None, token=None, document=None):
    body = json.dumps(document).encode() if document is not None else b""
    headers = [(b"content-type", b"application/json")] if document is not None else []
    if token:
        headers.append((b"authorization", f"Bearer {token}".encode()))
    sent = []

    async def receive():
        return {"type": "http.request", "body": body}

    async def send(message):
        sent.append(message)

    await app({
        "type": "http", "http_version": "1.1", "method": method,
        "path": path, "query_string": urlencode(query or {}).encode(),
        "headers": headers, "scheme": "http", "root_path": "",
    }, receive, send)
    response = b"".join(message["body"] for message in sent if message["type"] == "http.response.body")
    return sent[0]["status"], json.loads(response)


class PilotLogTests(unittest.TestCase):
    base = "/api/v1/scenarios/demo-indigirka-coal-v1"
    journal = base + "/pilot-log"
    key = "isolated-pilot-test-key"

    def setUp(self):
        work = Path(self.enterContext(TemporaryDirectory()))
        db_path = work / "pilot.sqlite3"
        self.enterContext(patch.dict(os.environ, {
            "ARCTICFLOW_SQLITE_PATH": str(db_path),
            "ARCTICFLOW_PILOT_TOKEN": self.key,
            "ARCTICFLOW_PILOT_ACTOR": "test-operator",
        }))
        from arcticflow.api import decisions, main, pilot
        from arcticflow.monitoring import seed
        from arcticflow.monitoring.pilot_log import pilot_decisions

        engine = create_engine(f"sqlite+pysqlite:///{db_path}")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(pilot, "engine", engine))
        self.enterContext(patch.object(decisions, "engine", engine))
        catalog = Path(os.environ.get("ARCTICFLOW_TEST_CATALOG", "data/synthetic/catalog.json"))
        pilot_decisions.metadata.create_all(engine)
        seed.load(catalog, engine)
        self.app = main.app

    def call(self, method, path, **kwargs):
        return asyncio.run(request(self.app, method, path, **kwargs))

    def for_cutoff(self, as_of="2026-09-22T00:00:00Z"):
        status, snapshot = self.call("GET", self.base + "/snapshot", query={
            "as_of": as_of, "point": "belaya-gora", "cargo": "coal",
        })
        self.assertEqual(status, 200, snapshot)
        return {key: snapshot[key] for key in ("revision", "snapshot_id", "point", "cargo", "as_of")}

    def decision(self, selected):
        status, journal = self.call("GET", self.journal, token=self.key, query=selected)
        self.assertEqual(status, 200, journal)
        return {
            **selected, "comparison_digest": journal["comparison_digest"], "client_id": str(uuid4()),
            "action": "follow_recommendation", "recommendation_choice": "individual", "reason": "Подтверждена мобилизация",
        }

    def test_permissions_revision_and_recommendation_validation(self):
        selected = self.for_cutoff()
        decision = self.decision(selected)
        for token in (None, "wrong"):
            self.assertEqual(self.call("GET", self.journal, token=token, query=selected)[0], 401)
            self.assertEqual(self.call("POST", self.journal, token=token, document=decision)[0], 401)
        for modified, expected in (
            (decision | {"snapshot_id": "wrong"}, 409),
            (decision | {"revision": "f" * 64}, 404),
            (decision | {"comparison_digest": "f" * 64}, 409),
            (decision | {"recommendation": {"deadline_kg": 500000}}, 422),
            (decision | {"recommendation_choice": "contingency_cost"}, 422),
        ):
            self.assertEqual(self.call("POST", self.journal, token=self.key, document=modified)[0], expected)
        self.assertEqual(self.call("GET", self.journal, token=self.key, query=selected)[1]["entries"], [])

    def test_concurrent_retry_audit_and_slice_isolation(self):
        selected = self.for_cutoff()
        decision = self.decision(selected)

        def submit():
            return self.call("POST", self.journal, token=self.key, document=decision)

        with ThreadPoolExecutor(2) as workers:
            first, second = [future.result() for future in (workers.submit(submit), workers.submit(submit))]
        self.assertEqual(first, second)
        status, entry = first
        self.assertEqual(status, 200, entry)
        self.assertEqual(entry["actor"], "test-operator")
        self.assertEqual(entry["recommendation_choice"], "individual")
        self.assertEqual(entry["comparison"]["recommendation"]["deadline_kg"], 120000)
        self.assertEqual(self.call("POST", self.journal, token=self.key, document=decision | {"reason": "Другая причина"})[0], 409)
        self.assertEqual(self.call("GET", self.journal, token=self.key, query=selected)[1]["entries"], [entry])
        later = self.for_cutoff("2026-09-24T00:00:00Z")
        self.assertEqual(self.call("GET", self.journal, token=self.key, query=later)[1]["entries"], [])
        with patch.dict(os.environ, {"ARCTICFLOW_PILOT_ACTOR": "other-operator"}):
            self.assertEqual(self.call("GET", self.journal, token=self.key, query=selected)[1]["entries"], [])

    def test_records_the_chosen_air_reserve_on_the_late_yana_slice(self):
        yana = "/api/v1/scenarios/yana-food-v2"
        journal_path = yana + "/pilot-log"
        filters = {"as_of": "2026-09-24T00:00:00Z", "point": "ust-kuyga", "cargo": "food"}
        status, snapshot = self.call("GET", yana + "/snapshot", query=filters)
        self.assertEqual(status, 200)
        selected = filters | {"revision": snapshot["revision"], "snapshot_id": snapshot["snapshot_id"]}
        status, journal = self.call("GET", journal_path, token=self.key, query=selected)
        self.assertEqual(status, 200)
        comparison = journal["comparison"]
        self.assertIsNone(comparison["recommendation"])
        self.assertEqual(comparison["contingency"], snapshot["contingency"])
        self.assertEqual(comparison["contingency"]["origin_class"], "synthetic")
        choices = {plan["strategy"]: plan for plan in comparison["contingency"]["plans"]}
        air_routes = {option["path_id"] for option in comparison["contingency"]["candidates"] if "air" in option["modes"]}
        self.assertTrue(any(move["path_id"] in air_routes for move in choices["cost"]["moves"]))
        status, entry = self.call("POST", journal_path, token=self.key, document=selected | {
            "comparison_digest": journal["comparison_digest"], "client_id": str(uuid4()),
            "action": "follow_recommendation", "recommendation_choice": "contingency_cost", "reason": "Подтверждена перевозка резервной партией",
        })
        self.assertEqual(status, 200, entry)
        self.assertEqual(entry["recommendation_choice"], "contingency_cost")
        self.assertEqual(entry["comparison"], comparison)
        self.assertEqual(self.call("GET", yana + "/snapshot", query=filters), (200, snapshot))

    def test_persistent_owner_key(self):
        from arcticflow.monitoring.pilot_credentials import initialize, pilot_token

        path = Path(self.enterContext(TemporaryDirectory())) / "credential"
        with patch.dict(os.environ, {"ARCTICFLOW_PILOT_TOKEN": "", "ARCTICFLOW_PILOT_TOKEN_FILE": str(path)}):
            initialize()
            token = pilot_token()
            self.assertTrue(token)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            initialize()
            self.assertEqual(pilot_token(), token)


if __name__ == "__main__":
    unittest.main()

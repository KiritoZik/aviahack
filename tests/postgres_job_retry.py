"""Integration check on the isolated Compose DB, with its polling worker stopped."""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.request import Request, urlopen

from sqlalchemy import func, select

from arcticflow.db import engine
from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring import planning_worker
from arcticflow.monitoring.pilot_credentials import pilot_token


def post(path, body):
    request = Request("http://frontend/api/v1/carrier/" + path, data=json.dumps(body).encode(),
                      headers={"Authorization": "Bearer " + pilot_token(), "Content-Type": "application/json"})
    with urlopen(request, timeout=30) as response:
        return json.load(response)


snap = post("snapshots", {"scenario_id": "demo-indigirka-coal-v1", "as_of": "2026-09-22T00:02:06Z"})
body = {"snapshot_id": snap["id"]}
job_id = post("jobs", body)["id"]
with patch.object(planning_worker, "calculate_preview", side_effect=RuntimeError("test: unavailable calculation")):
    assert planning_worker.work_once(engine, job_id)
failure = post("jobs", body)
assert failure["status"] == "failed" and failure["error"] == "test: unavailable calculation"
assert not planning_worker.work_once(engine, job_id)

with ThreadPoolExecutor(2) as pool:
    retries = list(pool.map(lambda _: post(f"jobs/{job_id}/retry", {}), range(2)))
assert all(job["status"] == "queued" and job["id"] == job_id and job["error"] == failure["error"] for job in retries)

calculate = planning_worker.calculate_preview


def expire_and_reclaim(*args, **kwargs):
    # The first owner is delayed. A second owner recovers the expired lease
    # and publishes before the delayed owner reports an error.
    assert not planning_worker.work_once(engine, job_id)
    with engine.begin() as conn:
        conn.execute(ledger.jobs.update().where(ledger.jobs.c.id == job_id).values(
            lease_until=datetime.now(timezone.utc) - timedelta(seconds=1)))
    with patch.object(planning_worker, "calculate_preview", calculate):
        assert planning_worker.work_once(engine, job_id)
    raise RuntimeError("test: stale lease")


with patch.object(planning_worker, "calculate_preview", expire_and_reclaim):
    assert planning_worker.work_once(engine, job_id)
done = post(f"jobs/{job_id}/retry", {})
assert done["status"] == "succeeded" and done["id"] == job_id and done["error"] == failure["error"]
assert not planning_worker.work_once(engine, job_id)
with engine.connect() as conn:
    count = conn.scalar(select(func.count()).select_from(ledger.records).where(
        ledger.records.c.stage == "run", ledger.records.c.parent_id == snap["id"]))
    assert count == 1
print("PostgreSQL: explicit retry of the same job, durable error, concurrent retries, expired lease and one published run.")

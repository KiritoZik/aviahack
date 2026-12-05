"""Durable jobs. Claim briefly, compute without locks, publish using the lease token."""
import logging
import time
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from contracts.event_replan import EventReplanInput
from sqlalchemy import and_, or_, select, update

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import ReplayObservation, Run, calculate_preview


def work_once(engine, identifier=None):
    jobs = ledger.jobs
    now = datetime.now(UTC)
    claimable = or_(jobs.c.status == "queued", and_(jobs.c.status == "running", jobs.c.lease_until <= now))
    with engine.begin() as connection:
        query = select(jobs).where(claimable)
        if identifier is not None:
            query = query.where(jobs.c.id == identifier)
        job = connection.execute(query.order_by(jobs.c.created_at).limit(1).with_for_update(skip_locked=True)).mappings().first()
        if job is None:
            return False
        token = str(uuid4())
        owner = jobs.c.id == job["id"]
        changed = connection.execute(update(jobs).where(owner, claimable).values(
            status="running", lease_token=token, lease_until=now + timedelta(minutes=5)))
        if not changed.rowcount:
            return False
        snapshot = ledger.read_record(connection, "snapshot", job["snapshot_id"])

    try:
        before = EventReplanInput.model_validate(snapshot["before_input"])
        after = EventReplanInput.model_validate(snapshot["after_input"])
        event = ReplayObservation.model_validate(snapshot["event"]) if snapshot["event"] else None
        run = Run(id=job["id"], snapshot_id=job["snapshot_id"], preview=calculate_preview(before, after, event, algorithm=snapshot["versions"]["algorithm"]))
    except Exception as exc:
        logging.exception("Calculation failed for %s", job["id"])
        with engine.begin() as connection:
            connection.execute(update(jobs).where(owner, jobs.c.lease_token == token).values(
                status="failed", error=str(exc)[:1000], lease_until=None, lease_token=None))
        return True

    with engine.begin() as connection:
        finished = connection.execute(update(jobs).where(owner, jobs.c.lease_token == token).values(
            status="succeeded", error=None, lease_until=None, lease_token=None))
        if finished.rowcount:
            ledger.append_record(connection, "run", job["actor"], run.model_dump(mode="json"), parent_id=job["snapshot_id"])
    return True


if __name__ == "__main__":
    from arcticflow.db import engine
    while True:
        if not work_once(engine):
            time.sleep(0.25)

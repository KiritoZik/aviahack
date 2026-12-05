"""Reported resource outages kept as dated, append-only carrier records."""

from sqlalchemy import select

from contracts.event_replan import ResourceDisruption
from arcticflow.monitoring import carrier_ledger as ledger

STAGE = "outage"


def resource_events_at(connection, scenario_id, as_of):
    rows = ledger.records.c
    return list(connection.scalars(
        select(rows.payload)
        .where(
            rows.stage == STAGE,
            rows.payload["scenario_id"].as_string() == scenario_id,
            rows.known_at <= as_of,
        )
        .order_by(rows.known_at, rows.created_at, rows.id)
    ))


def disruptions_at(connection, scenario_id, as_of):
    return [
        ResourceDisruption(
            event_id=row["id"], resource_id=row["resource_id"], validity=row["validity"],
            known_at=row["known_at"], source_ref=row["source_ref"], availability_basis=row["availability_basis"],
        )
        for row in resource_events_at(connection, scenario_id, as_of)
    ]

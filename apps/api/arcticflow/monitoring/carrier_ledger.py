import json
from datetime import UTC, datetime
from hashlib import sha256

from sqlalchemy import Column, DateTime, ForeignKey, Index, Integer, String, Table, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from arcticflow.monitoring.catalog import document, scenarios

WORKSPACE = "yana-carrier-replay"

workspace = Table(
    "carrier_workspace",
    scenarios.metadata,
    Column("id", String(80), primary_key=True),
    Column("resource_revision", Integer, nullable=False),
)

records = Table(
    "carrier_replay_record",
    scenarios.metadata,
    Column("id", String(80), primary_key=True),
    Column("stage", String(24), nullable=False),
    Column("parent_id", String(80), ForeignKey("carrier_replay_record.id")),
    Column("actor", String(120), nullable=False),
    Column("known_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("payload", document, nullable=False),
    Index("ix_carrier_replay_stage_parent", "stage", "parent_id"),
    Index("ix_carrier_replay_stage_known", "stage", "known_at", "created_at"),
)


def digest(value: object) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode()).hexdigest()


def record_id(stage: str, identity: object) -> str:
    return f"{stage}-{digest(identity)}"


def lock_workspace(connection) -> int:
    # Establish the same write lock before reading any state on both engines.
    insert = postgres_insert if connection.dialect.name == "postgresql" else sqlite_insert
    connection.execute(
        insert(workspace).values(id=WORKSPACE, resource_revision=0).on_conflict_do_nothing(index_elements=["id"])
    )
    return connection.scalar(
        update(workspace)
        .where(workspace.c.id == WORKSPACE)
        .values(resource_revision=workspace.c.resource_revision)
        .returning(workspace.c.resource_revision)
    )


def advance_workspace(connection) -> None:
    connection.execute(
        update(workspace)
        .where(workspace.c.id == WORKSPACE)
        .values(resource_revision=workspace.c.resource_revision + 1)
    )


def read_record(connection, stage: str, identifier: str) -> dict | None:
    return connection.scalar(select(records.c.payload).where(records.c.stage == stage, records.c.id == identifier))


def latest_event(connection, as_of: datetime, before_id: str | None = None) -> dict | None:
    query = select(records.c.payload).where(records.c.stage == "event", records.c.known_at <= as_of)
    if before_id is not None:
        anchor = connection.execute(
            select(records.c.known_at, records.c.created_at)
            .where(records.c.stage == "event", records.c.id == before_id)
        ).one()
        query = query.where(or_(
            records.c.known_at < anchor.known_at,
            and_(records.c.known_at == anchor.known_at, records.c.created_at < anchor.created_at),
            and_(records.c.known_at == anchor.known_at, records.c.created_at == anchor.created_at, records.c.id < before_id),
        ))
    return connection.scalar(query.order_by(records.c.known_at.desc(), records.c.created_at.desc(), records.c.id.desc()).limit(1))


def executions(connection, as_of: datetime | None = None) -> list[dict]:
    query = select(records.c.payload).where(records.c.stage == "execution")
    if as_of is not None:
        query = query.where(records.c.known_at <= as_of)
    return list(connection.scalars(query.order_by(records.c.known_at, records.c.id)))


def decisions(connection) -> list[dict]:
    return list(connection.scalars(select(records.c.payload).where(records.c.stage == "decision")))


def append_record(connection, stage: str, actor: str, payload: dict, *, parent_id=None, known_at=None) -> None:
    connection.execute(records.insert().values(
        id=payload["id"],
        stage=stage,
        parent_id=parent_id,
        actor=actor,
        known_at=known_at,
        created_at=datetime.now(UTC),
        payload=payload,
    ))


jobs = Table(
    "carrier_planning_job", scenarios.metadata,
    Column("id", String(80), primary_key=True),
    Column("snapshot_id", String(80), ForeignKey(records.c.id), nullable=False, unique=True),
    Column("status", String(16), nullable=False),
    Column("actor", String(120), nullable=False),
    Column("lease_token", String(36)),
    Column("lease_until", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("error", String),
)

reservations = Table(
    "carrier_reservation", scenarios.metadata,
    Column("decision_id", String(80), ForeignKey(records.c.id), primary_key=True),
    Column("resource_id", String, primary_key=True),
    Column("start", DateTime(timezone=True), primary_key=True),
    Column("end", DateTime(timezone=True), nullable=False),
    Index("ix_carrier_resource_period", "resource_id", "start", "end"),
)

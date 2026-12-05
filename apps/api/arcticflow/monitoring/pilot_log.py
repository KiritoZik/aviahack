from sqlalchemy import Column, DateTime, ForeignKeyConstraint, Index, String, Table, Text, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from arcticflow.monitoring.catalog import document, scenarios

pilot_decisions = Table(
    "pilot_decision_log",
    scenarios.metadata,
    Column("actor", String(120), primary_key=True),
    Column("client_id", String(36), primary_key=True),
    Column("scenario_id", Text, nullable=False),
    Column("revision", String(64), nullable=False),
    Column("snapshot_id", Text, nullable=False),
    Column("as_of", DateTime(timezone=True), nullable=False),
    Column("point", String(120), nullable=False),
    Column("cargo", String(120), nullable=False),
    Column("action", String(32), nullable=False),
    Column("recommendation_choice", String(32)),
    Column("reason", Text, nullable=False),
    Column("comparison", document, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    ForeignKeyConstraint(
        ["scenario_id", "revision"],
        ["monitoring_release_revision.scenario_id", "monitoring_release_revision.digest"],
    ),
    Index("ix_pilot_decision_slice", "actor", "scenario_id", "revision", "as_of", "point", "cargo", "created_at"),
)


def get_entry(connection, actor, client_id):
    return connection.execute(
        select(pilot_decisions).where(
            pilot_decisions.c.actor == actor, pilot_decisions.c.client_id == client_id
        )
    ).mappings().one_or_none()


def list_entries(connection, actor, scenario_id, revision, as_of, point, cargo):
    return connection.execute(
        select(pilot_decisions)
        .where(
            pilot_decisions.c.actor == actor,
            pilot_decisions.c.scenario_id == scenario_id,
            pilot_decisions.c.revision == revision,
            pilot_decisions.c.as_of == as_of,
            pilot_decisions.c.point == point,
            pilot_decisions.c.cargo == cargo,
        )
        .order_by(pilot_decisions.c.created_at.desc(), pilot_decisions.c.client_id)
        .limit(50)
    ).mappings().all()


def insert_entry(connection, values):
    insert = postgres_insert if connection.dialect.name == "postgresql" else sqlite_insert
    connection.execute(
        insert(pilot_decisions).values(**values).on_conflict_do_nothing(index_elements=["actor", "client_id"])
    )
    return get_entry(connection, values["actor"], values["client_id"])

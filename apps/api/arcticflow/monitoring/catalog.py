from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    ForeignKeyConstraint,
    MetaData,
    Table,
    Text,
    and_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB

document = JSON().with_variant(JSONB(), "postgresql")

scenarios = Table(
    "scenario_catalog",
    MetaData(),
    Column("id", Text, primary_key=True),
    Column("label", Text, nullable=False),
    Column("origin_class", Text, nullable=False),
    Column("reference_cutoffs", document, nullable=False),
)


def payload_table(name):
    return Table(
        name,
        scenarios.metadata,
        Column("id", Text, ForeignKey("scenario_catalog.id"), primary_key=True),
        Column("payload", document, nullable=False),
    )


bundles = payload_table("decision_bundle")
outcomes = payload_table("evaluation_evidence")
outcomes.append_column(Column("revision", Text))
outcome_revisions = Table(
    "evaluation_revision", scenarios.metadata,
    Column("scenario_id", Text, ForeignKey("scenario_catalog.id"), primary_key=True),
    Column("digest", Text, primary_key=True), Column("payload", JSON, nullable=False),
)

# Only versioned inputs published by the importer appear in the observer API.
releases = Table(
    "monitoring_release",
    scenarios.metadata,
    Column("id", Text, ForeignKey("decision_bundle.id"), primary_key=True),
)

revisions = Table(
    "monitoring_release_revision",
    scenarios.metadata,
    Column("scenario_id", Text, ForeignKey("scenario_catalog.id"), primary_key=True),
    Column("digest", Text, primary_key=True),
    Column("scenario", document, nullable=False),
    Column("bundle", document, nullable=False),
    Column("outcomes", document, nullable=False),
)

active_revisions = Table(
    "monitoring_release_active",
    scenarios.metadata,
    Column("scenario_id", Text, primary_key=True),
    Column("digest", Text, nullable=False),
    ForeignKeyConstraint(
        ["scenario_id", "digest"],
        [
            "monitoring_release_revision.scenario_id",
            "monitoring_release_revision.digest",
        ],
    ),
)


def outcome_payload(connection, scenario_id: str, revision: str | None):
    if revision is None:
        return connection.scalar(select(outcomes.c.payload).where(outcomes.c.id == scenario_id))
    return connection.scalar(select(outcome_revisions.c.payload).where(
        outcome_revisions.c.scenario_id == scenario_id,
        outcome_revisions.c.digest == revision,
    ))


def release_query(
    scenario_id: str, revision: str | None, include_outcomes: bool = False
):
    columns = [revisions.c.digest, revisions.c.bundle]
    if include_outcomes:
        columns.append(revisions.c.outcomes)
    query = select(*columns).where(revisions.c.scenario_id == scenario_id)
    if revision is not None:
        return query.where(revisions.c.digest == revision)
    return query.join(
        active_revisions,
        and_(
            revisions.c.scenario_id == active_revisions.c.scenario_id,
            revisions.c.digest == active_revisions.c.digest,
        ),
    )


forecast_publications = Table(
    "forecast_publication", scenarios.metadata,
    Column("key", Text, primary_key=True), Column("digest", Text, nullable=False),
)

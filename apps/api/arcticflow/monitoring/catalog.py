from sqlalchemy import (
    JSON,
    Column,
    ForeignKey,
    MetaData,
    Table,
    Text,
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

# Only versioned inputs published by the importer appear in the observer API.
releases = Table(
    "monitoring_release",
    scenarios.metadata,
    Column("id", Text, ForeignKey("decision_bundle.id"), primary_key=True),
)

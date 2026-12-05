from sqlalchemy import Column, MetaData, Table, Text
from sqlalchemy.dialects.postgresql import JSONB


scenarios = Table(
    "scenario_catalog",
    MetaData(),
    Column("id", Text, primary_key=True),
    Column("label", Text, nullable=False),
    Column("origin_class", Text, nullable=False),
    Column("reference_cutoffs", JSONB, nullable=False),
)

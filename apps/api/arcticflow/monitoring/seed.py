from pathlib import Path

from pydantic import TypeAdapter
from sqlalchemy.dialects.postgresql import insert

from arcticflow.db import engine
from arcticflow.monitoring.catalog import scenarios
from contracts.scenario import Scenario


def main() -> None:
    catalog_path = Path("data/catalog.json")
    catalog = TypeAdapter(list[Scenario]).validate_json(catalog_path.read_bytes())
    ids = {scenario.id for scenario in catalog}
    if not catalog or (len(ids) != len(catalog)):
        raise ValueError(f"{catalog_path} must contain at least one scenario and unique IDs")

    values = [scenario.model_dump(mode="json") for scenario in catalog]
    statement = insert(scenarios).values(values).on_conflict_do_nothing(index_elements=["id"])
    with engine.begin() as connection:
        connection.execute(statement)


if __name__ == "__main__":
    main()

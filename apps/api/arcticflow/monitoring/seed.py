from pathlib import Path

from contracts.decision import Bundle, Evidence
from contracts.scenario import Scenario
from pydantic import TypeAdapter
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from arcticflow.db import engine
from arcticflow.monitoring.catalog import bundles, outcomes, releases, scenarios


def main(catalog_path: Path = Path("data/catalog.json")) -> None:
    catalog = TypeAdapter(list[Scenario]).validate_json(catalog_path.read_bytes())
    ids = {scenario.id for scenario in catalog}
    if not catalog or (len(ids) != len(catalog)):
        raise ValueError(
            f"{catalog_path} must contain at least one scenario and unique IDs"
        )

    values = [scenario.model_dump(mode="json") for scenario in catalog]
    with engine.begin() as connection:
        insert = (
            sqlite_insert if connection.dialect.name == "sqlite" else postgresql_insert
        )
        connection.execute(
            insert(scenarios).values(values).on_conflict_do_nothing(index_elements=["id"])
        )
        for file in sorted(catalog_path.parent.glob("*.outcomes.json")):
            scenario_id = file.name.removesuffix(".outcomes.json")
            bundle = Bundle.model_validate_json(
                (file.parent / f"{scenario_id}.json").read_bytes()
            )
            if bundle.id != scenario_id or bundle.id not in ids:
                raise ValueError(f"Unknown bundle: {scenario_id}")
            later = TypeAdapter(list[Evidence]).validate_json(file.read_bytes())
            for table, payload in (
                (bundles, bundle.model_dump(mode="json")),
                (outcomes, [r.model_dump(mode="json") for r in later]),
            ):
                connection.execute(
                    insert(table)
                    .values(id=scenario_id, payload=payload)
                    .on_conflict_do_nothing(index_elements=["id"])
                )

            connection.execute(
                insert(releases).values(id=scenario_id).on_conflict_do_nothing(index_elements=["id"])
            )


if __name__ == "__main__":
    main()

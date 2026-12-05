import json
from hashlib import sha256
from pathlib import Path

from contracts.decision import Bundle, Evidence
from contracts.scenario import Scenario
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from arcticflow.monitoring.catalog import (
    active_revisions,
    bundles,
    outcomes,
    releases,
    revisions,
    scenarios,
)


def load_packages(catalog_path: Path):
    catalog = TypeAdapter(list[Scenario]).validate_json(catalog_path.read_bytes())
    entries = {scenario.id: scenario.model_dump(mode="json") for scenario in catalog}
    if not catalog or len(entries) != len(catalog):
        raise ValueError(
            f"{catalog_path} must contain at least one scenario and unique IDs"
        )

    packages = {}
    for file in sorted(catalog_path.parent.glob("*.json")):
        if file == catalog_path:
            continue
        scenario_id, separator, kind = file.stem.partition(".")
        if scenario_id not in entries:
            raise ValueError(f"Scenario missing from {catalog_path}: {file.name}")
        if separator and kind not in {"outcomes", "allocation"}:
            raise ValueError(f"Unknown package file: {file.name}")
        packages.setdefault(scenario_id, set()).add(file.name)

    validated = {}
    for scenario_id, filenames in packages.items():
        bundle_name = f"{scenario_id}.json"
        outcomes_name = f"{scenario_id}.outcomes.json"
        allocation_name = f"{scenario_id}.allocation.json"
        if not {bundle_name, outcomes_name} <= filenames:
            raise ValueError(
                f"{scenario_id} requires both {bundle_name} and {outcomes_name}"
            )
        bundle_path = catalog_path.parent / bundle_name
        payload = json.loads(bundle_path.read_bytes())
        if allocation_name in filenames:
            if not isinstance(payload, dict) or payload.get("allocation") is not None:
                raise ValueError(f"Use one allocation input for {scenario_id}")
            payload["allocation"] = json.loads(
                (catalog_path.parent / allocation_name).read_bytes()
            )
            if payload["allocation"] is None:
                raise ValueError(f"{allocation_name} requires an allocation object")
        bundle = Bundle.model_validate(payload)
        if bundle.id != scenario_id:
            raise ValueError(
                f"{bundle_path} declares a different scenario ID: {bundle.id}"
            )
        later = TypeAdapter(list[Evidence]).validate_json(
            (catalog_path.parent / outcomes_name).read_bytes()
        )
        validated[scenario_id] = {
            "scenario": entries[scenario_id],
            "bundle": bundle.model_dump(mode="json"),
            "outcomes": [record.model_dump(mode="json") for record in later],
        }
    return entries, validated


def store_revision(connection, insert, scenario_id, package):
    canonical = json.dumps(
        package,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    digest = sha256(canonical).hexdigest()
    connection.execute(
        insert(revisions)
        .values(scenario_id=scenario_id, digest=digest, **package)
        .on_conflict_do_nothing(index_elements=["scenario_id", "digest"])
    )
    return digest


def activate(connection, insert, scenario_id, digest):
    connection.execute(
        insert(active_revisions)
        .values(scenario_id=scenario_id, digest=digest)
        .on_conflict_do_update(index_elements=["scenario_id"], set_={"digest": digest})
    )


def current_revision(connection, insert, scenario, published):
    scenario_id = scenario["id"]
    digest = connection.scalar(
        select(active_revisions.c.digest).where(
            active_revisions.c.scenario_id == scenario_id
        )
    )
    if digest is not None:
        return digest

    bundle = connection.scalar(
        select(bundles.c.payload).where(bundles.c.id == scenario_id)
    )
    later = connection.scalar(
        select(outcomes.c.payload).where(outcomes.c.id == scenario_id)
    )
    if bundle is None and later is None and not published:
        return None
    if bundle is None or later is None:
        raise ValueError(f"Incomplete stored release for {scenario_id}")
    digest = store_revision(
        connection,
        insert,
        scenario_id,
        {"scenario": scenario, "bundle": bundle, "outcomes": later},
    )
    activate(connection, insert, scenario_id, digest)
    return digest


def load(catalog_path: Path, engine) -> None:
    entries, packages = load_packages(catalog_path)
    imported = {}
    with engine.begin() as connection:
        insert = (
            sqlite_insert if connection.dialect.name == "sqlite" else postgresql_insert
        )
        connection.execute(
            insert(scenarios)
            .values([entries[scenario_id] for scenario_id in sorted(entries)])
            .on_conflict_do_nothing(index_elements=["id"])
        )
        published = set(connection.scalars(select(releases.c.id)))
        missing = (published & entries.keys()) - packages.keys()
        if missing:
            raise ValueError(
                f"Published scenarios missing their package files: {', '.join(sorted(missing))}"
            )
        for scenario_id in sorted(published | packages.keys()):
            # Serialize publishers per scenario in PostgreSQL. SQLite locks on the first write.
            scenario = (
                connection.execute(
                    select(scenarios)
                    .where(scenarios.c.id == scenario_id)
                    .with_for_update()
                )
                .mappings()
                .one()
            )
            previous = current_revision(
                connection, insert, dict(scenario), scenario_id in published
            )
            if scenario_id not in packages:
                continue

            package = packages[scenario_id]
            digest = store_revision(connection, insert, scenario_id, package)
            imported[scenario_id] = digest
            if digest != previous:
                metadata = package["scenario"]
                connection.execute(
                    scenarios.update()
                    .where(scenarios.c.id == scenario_id)
                    .values(
                        label=metadata["label"],
                        origin_class=metadata["origin_class"],
                        reference_cutoffs=metadata["reference_cutoffs"],
                    )
                )
                for table, payload in (
                    (bundles, package["bundle"]),
                    (outcomes, package["outcomes"]),
                ):
                    connection.execute(
                        insert(table)
                        .values(id=scenario_id, payload=payload)
                        .on_conflict_do_update(
                            index_elements=["id"], set_={"payload": payload}
                        )
                    )
                activate(connection, insert, scenario_id, digest)
            if scenario_id not in published:
                connection.execute(
                    insert(releases)
                    .values(id=scenario_id)
                    .on_conflict_do_nothing(index_elements=["id"])
                )

    for scenario_id, digest in imported.items():
        print(f"{scenario_id}: {digest}", flush=True)


def main(catalog_path: Path = Path("data/catalog.json")) -> None:
    from arcticflow.db import engine

    load(catalog_path, engine)


if __name__ == "__main__":
    main()

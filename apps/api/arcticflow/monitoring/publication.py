"""Convert changes in prepared source files into dated recalculation requests."""
from collections import defaultdict
from datetime import datetime

from forecast.operating import EXPECTED_FIELDS, get_operating_archive
from sqlalchemy import select

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.catalog import forecast_publications


def dated_inputs(bundle):
    for receipt in bundle["receipts"]:
        yield ("document", receipt["lot"], receipt["act_id"], receipt["kind"]), receipt, None
    for report in bundle["evidence"]:
        if report["kind"] != "historical_outcome":
            yield ("evidence", report["segment"], report["measure"], report["source_ref"], report["period"]["start"]), report, report["segment"]
    for series in bundle.get("hydro", []):
        for day in series["readings"]:
            yield ("hydro", series["segment"], day["day"], day["source_ref"]), day, series["segment"]
    stations = bundle.get("station_levels") or {}
    for bulletin in stations.get("bulletins", []):
        yield ("station", bulletin["day"], bulletin["source_ref"]), bulletin, None


def changed_inputs(previous, current):
    prior = {key: value for key, value, _ in dated_inputs(previous)}
    return {(max(datetime.fromisoformat(value[k]) for k in ("known_at", "issued_at", "occurred_at") if value.get(k)), segment)
            for key, value, segment in dated_inputs(current) if value != prior.get(key)}


def publish_weather(connection, insert):
    archive = get_operating_archive()
    releases = defaultdict(list)
    for record in archive["records"]:
        releases[record["release_id"]].append(record)
    table = forecast_publications
    stored = dict(connection.execute(select(table.c.key, table.c.digest)).all())
    changes = set()
    for release, rows in releases.items():
        if len(rows) != len(EXPECTED_FIELDS) or {(r["member"], r["lead_hours"]) for r in rows} != EXPECTED_FIELDS:
            continue
        rows.sort(key=lambda r: (r["member"], r["lead_hours"]))
        cutoff = max(datetime.fromisoformat(r["known_at"]) for r in rows)
        for region in set.intersection(*(set(r["regions"]) for r in rows)):
            key = f"{release}/{region}"
            # A change in the reported coverage or source can change the
            # decision even when the downloaded GRIB bytes are identical.
            digest = ledger.digest([
                dict(record, regions={region: record["regions"][region]}) for record in rows
            ])
            if digest == stored.get(key):
                continue
            connection.execute(insert(table).values(key=key, digest=digest)
                               .on_conflict_do_update(index_elements=["key"], set_={"digest": digest}))
            if "initialized" in stored:
                changes.add((cutoff, region))
    connection.execute(insert(table).values(key="initialized", digest="1")
                       .on_conflict_do_nothing(index_elements=["key"]))
    return changes

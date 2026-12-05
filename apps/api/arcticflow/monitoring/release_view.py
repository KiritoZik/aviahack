from datetime import datetime

from contracts.decision import Bundle, Evidence, Leg, Period, Receipt
from logistics.routing.event_replan_fixture import CarrierCaseUnavailable, prepare_carrier_case
from fastapi import HTTPException

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.catalog import release_query
from arcticflow.monitoring.facts import with_executions


def sounding_evidence(events, legs):
    ends = {}
    for leg in legs:
        ends[leg.segment] = max(leg.end, ends.get(leg.segment, leg.end))
    reports = []
    for event in events:
        segment = event["segment"]
        observed_at = datetime.fromisoformat(event["observed_at"])
        if segment not in ends:
            continue
        period = event.get("validity")
        if period is None:
            if ends[segment] <= observed_at:
                continue
            period = Period(start=observed_at, end=ends[segment])
        reports.append(Evidence(
            kind="observation", segment=segment, measure="dispatcher_sounding_depth", unit="cm",
            value=f'{event["depth_cm"]:g}', issued_at=event["published_at"], known_at=event["known_at"],
            period=period, source_ref=event["source_ref"],
            observed_at=observed_at if event.get("schema_version") == 2 else None,
            quality=("Учебный промер диспетчера. Период действия указан в документе."
                     if event.get("schema_version") == 2 else
                     "Учебный промер диспетчера. Действие ограничено интервалом учебных рейсов."),
        ))
    return reports


def current_soundings(connection, bundle, as_of):
    events = ledger.sounding_events(connection, as_of)
    if not events:
        return []
    try:
        case = prepare_carrier_case(bundle)
    except CarrierCaseUnavailable:
        return []
    return sounding_evidence(events, case.river_legs)


def release_view(connection, scenario_id, as_of, revision=None, snapshot_id=None, point=None, cargo=None):
    pinned = None
    if snapshot_id:
        pinned = ledger.read_record(connection, "snapshot", snapshot_id)
        if not pinned or pinned["scenario_id"] != scenario_id:
            raise HTTPException(404, "carrier_snapshot_not_found")
        if datetime.fromisoformat(pinned["as_of"]) != as_of or (revision and revision != pinned["source_revision"]):
            raise HTTPException(409, "carrier_snapshot_slice_mismatch")
        if any(pinned.get(field) and pinned[field] != value for field, value in (("point", point), ("cargo", cargo))):
            raise HTTPException(409, "carrier_snapshot_slice_mismatch")
        revision = pinned["source_revision"]
    row = connection.execute(release_query(scenario_id, revision)).mappings().one_or_none()
    if not row:
        raise HTTPException(404, "scenario_data_unavailable")
    bundle = Bundle.model_validate(row["bundle"])
    if pinned:
        acts = pinned.get("monitoring_receipts")
        if acts is None:  # pre-0008 snapshots only froze the manifest's receipt list
            historical = with_executions(bundle, [], as_of)
            frozen = {a["lot"] for a in pinned["after_input"]["receipts"]}
            acts = [r.model_dump() for r in historical.receipts if r.lot not in frozen] + pinned["after_input"]["receipts"]
        docs = pinned.get("monitoring_soundings")
        evidence = ([Evidence.model_validate(e) for e in docs] if docs is not None else
                    sounding_evidence([pinned["event"]] if pinned.get("event") else [],
                                      (Leg.model_validate(leg) for trip in pinned["after_input"]["trips"]
                                       for leg in trip["path"]["legs"])))
        return bundle.model_copy(update={"receipts": [Receipt.model_validate(r) for r in acts],
                                         "evidence": [*bundle.evidence, *evidence]}), row["digest"], snapshot_id
    rows = [r for r in ledger.executions(connection, as_of) if r.get("scenario_id", "yana-food-v2") == scenario_id]
    evidence = current_soundings(connection, bundle, as_of)
    content = [(r["id"], r["known_at"]) for r in rows] + [e.model_dump(mode="json") for e in evidence]
    state = with_executions(bundle, rows, as_of)
    return state.model_copy(update={"evidence": [*bundle.evidence, *evidence]}), row["digest"], ledger.digest(content) if content else None

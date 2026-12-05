"""Find published manifests that can use a changed reach or a booked resource."""
from contracts.decision import Bundle
from logistics.routing.event_replan_fixture import CarrierCaseUnavailable, prepare_carrier_case
from sqlalchemy import select

from arcticflow.monitoring.catalog import active_revisions, release_query


def active_carrier_cases(connection, cutoff=None):
    for scenario_id in connection.scalars(select(active_revisions.c.scenario_id).order_by(active_revisions.c.scenario_id)):
        release = connection.execute(release_query(scenario_id, None)).mappings().one()
        bundle = Bundle.model_validate(release["bundle"])
        if cutoff is not None and bundle.known_at > cutoff:
            continue
        try:
            case = prepare_carrier_case(bundle)
        except CarrierCaseUnavailable:
            continue
        if cutoff is None or case.manifest.known_at <= cutoff:
            yield scenario_id, case


def is_published_reach(connection, segment):
    return any(leg.segment == segment for _, case in active_carrier_cases(connection) for leg in case.river_legs)


def affected_manifests(connection, cutoff, *, owner=None, resources=(), segments=(), region=None, sounding=False):
    candidates = {
        scenario_id: (
            {r.id for r in case.fleet},
            {leg.segment for leg in case.river_legs} if sounding
            else {leg.segment for trip in case.trips for leg in trip.path.legs},
            case.weather_region,
        )
        for scenario_id, case in active_carrier_cases(connection, cutoff)
        if owner is None or owner == scenario_id or ("-copy-" not in owner and "-copy-" not in scenario_id)
    }

    # A restriction can move one lot onto a vessel used on another reach.
    # Include the connected manifests even when the new sounding does not apply there.
    affected = set()
    fleet, reaches = set(resources), set(segments)
    while True:
        matches = {sid for sid, (ships, legs, weather) in candidates.items() if sid not in affected and
                   (sid == owner or (region is not None and region == weather) or fleet & ships or reaches & legs)}
        if not matches:
            break
        for sid in matches:
            fleet.update(candidates[sid][0])
            reaches.update(candidates[sid][1])
        affected.update(matches)
    return sorted(affected)

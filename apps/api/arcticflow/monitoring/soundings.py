"""Resolve available sounding documents against the river legs of a published carrier case."""
from collections import defaultdict

from logistics.routing.event_replan_fixture import CarrierCaseUnavailable, prepare_carrier_case

from arcticflow.monitoring import carrier_ledger as ledger
from arcticflow.monitoring.carrier_replay import ReplayObservation, SoundingReach


def reaches_at(bundle, as_of=None) -> list[SoundingReach]:
    try:
        case = prepare_carrier_case(bundle)
    except CarrierCaseUnavailable:
        return []
    if as_of is not None and case.manifest.known_at > as_of:
        return []
    segments = defaultdict(list)
    for trip in case.trips:
        for leg in trip.path.legs:
            if leg.mode == "river" and leg.operation == "sail":
                segments[leg.segment].append((leg, trip.path.label))
    return [
        SoundingReach(segment=segment, start=min(leg.start for leg, _ in entries),
                      end=max(leg.end for leg, _ in entries), trips=sorted({label for _, label in entries}))
        for segment, entries in sorted(segments.items())
    ]


def observations_at(connection, bundle, as_of) -> tuple[ReplayObservation, ...]:
    rows = ledger.sounding_events(connection, as_of)
    if not rows:
        return ()
    ends = {reach.segment: reach.end for reach in reaches_at(bundle, as_of)}
    events = (ReplayObservation.model_validate(row) for row in rows)
    # A legacy document's inferred end depends on the active manifest revision.
    return tuple(event for event in events if event.segment in ends
                 and (event.validity is not None or event.observed_at < ends[event.segment]))


def before_sounding(observations: tuple[ReplayObservation, ...], event_id: str) -> tuple[ReplayObservation, ...]:
    return observations[:next((i for i, event in enumerate(observations) if event.id == event_id), len(observations))]


def preview_observations(history: tuple[ReplayObservation, ...], event: ReplayObservation | None):
    """Keep the other known documents on both sides of the comparison."""
    if event is None:
        return history, ()
    for i, saved in enumerate(history):
        if saved.id == event.id and saved.known_at == event.known_at:
            return history[:i], history[i + 1:]
    return (
        tuple(saved for saved in history if saved.id != event.id and saved.known_at <= event.known_at),
        tuple(saved for saved in history if saved.id != event.id and saved.known_at > event.known_at),
    )

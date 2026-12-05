"""Shared training assumptions for the Yana carrier replay."""

from contracts.decision import AllocationCase, Bundle, Resource
from contracts.event_replan import EventTrip

YANA_CORRIDOR = "Яна · Усть-Куйга — Северный (№ 1399, 126 км)"
YANA_SHORTFALL_RATES = {1: 300, 2: 90, 3: 20}
YANA_UNIT_KG = 500


def prepare_yana_case(bundle: Bundle) -> tuple[AllocationCase, list[Resource], list[EventTrip]]:
    manifest = bundle.allocation
    if manifest is None:
        raise ValueError("В версии Яны нет манифеста общего рейса")
    approved_path = manifest.demands[0].shipment.baseline
    reserve_path = next((path for path in bundle.shipment.alternatives if path.id == "yana-reserve"), None)
    if reserve_path is None or any(
        leg.segment != YANA_CORRIDOR for path in (approved_path, reserve_path) for leg in path.legs
    ):
        raise ValueError("Для участка № 1399 нужна версионная конфигурация флота")

    trips = [
        EventTrip(
            path=approved_path, empty_draft_cm=82, full_draft_cm=110, fixed_cost_rub=45_000,
            source_ref="Учебная кривая осадки и фиксированная ставка совместного рейса.",
        ),
        EventTrip(
            path=reserve_path, empty_draft_cm=80, full_draft_cm=95, fixed_cost_rub=24_000,
            source_ref="Учебная кривая осадки и фиксированная ставка малого резерва.", reserve=True,
        ),
    ]
    fleet_ids = {leg.resources[0] for trip in trips for leg in trip.path.legs}
    fleet = [resource for resource in bundle.resources if resource.id in fleet_ids]
    if len(fleet) != len(fleet_ids):
        raise ValueError("В версии Яны отсутствует ресурс одного из учебных рейсов")
    return manifest, fleet, trips

"""Enumerate the booked calls of one lot. All actions use half-open time intervals."""

from datetime import datetime, timedelta
from decimal import Decimal
from math import floor

from contracts.decision import Action, Evidence, Option, Path, Period, Resource, Shipment
from forecast.ice import ice_conflicts
from forecast.river import PassageForecast


def overlaps(start, end, period):
    return start < period.end and period.start < end


def assess(
    path: Path,
    shipment: Shipment,
    resources: dict[str, Resource],
    as_of: datetime,
    requested_kg: int,
    protected: dict[str, list[Period]],
    forecasts: dict[str, PassageForecast] | None = None,
    reports: list[Evidence] | None = None,
) -> Option:
    rejected, unknown, limits = [], [], []
    kg = requested_kg
    density = Decimal(shipment.mass_kg) / Decimal(str(shipment.volume_m3))
    latest = path.legs[0].start - timedelta(hours=path.mobilize_h)
    node = shipment.origin
    previous_end = None
    positions = {}
    uses = {}
    for leg in path.legs:
        if node != leg.origin or (
            previous_end is not None and leg.start < previous_end
        ):
            rejected.append(f"{leg.segment} · разрыв в маршруте или расписании")
        node, previous_end = leg.destination, leg.end
        if leg.window is None:
            unknown.append(f"{leg.segment} · окно не подтверждено")
        elif leg.start < leg.window.start or leg.end > leg.window.end:
            rejected.append(f"{leg.segment} · выход за границу окна")
        if any(overlaps(leg.start, leg.end, ban) for ban in leg.bans):
            rejected.append(f"{leg.segment} · запрет в интервале движения")
        if leg.operation == "sail" and leg.mode in ("sea", "river"):
            unknown.extend(ice_conflicts(reports or [], leg))
            water = (forecasts or {}).get(leg.segment)
            depth = water.depth_for(leg.start, leg.end) if water else leg.depth_m
            if depth is None or leg.draft_m is None:
                unknown.append(f"{leg.segment} · нет глубины или осадки" + (" на весь переход" if water else ""))
            else:
                required = Decimal(str(leg.draft_m)) + Decimal(str(leg.margin_m))
                if water:
                    limits.append(
                        f"{leg.segment} · осторожный прогноз {depth * 100:.0f} см, "
                        f"осадка с запасом {required * 100:.0f} см"
                    )
                if required > Decimal(str(depth)):
                    rejected.append(
                        f"{leg.segment} · недостаточная глубина для расчётной осадки"
                    )
        if leg.operation == "transfer":
            if leg.transfer_kg_h is None:
                unknown.append(f"{leg.segment} · неизвестна мощность перевалки")
            else:
                hours = (leg.end - leg.start).total_seconds() / 3600
                kg = min(kg, floor(hours * leg.transfer_kg_h))
        for rid in leg.resources:
            r = resources.get(rid)
            if r is None:
                unknown.append(f"{rid} · ресурс не подтверждён")
                continue
            for required in r.requires:
                if required not in leg.resources:
                    rejected.append(f"{rid} · требуется ресурс {required}")
            if rid in positions:
                prev_node, prev_end = positions[rid]
                if prev_node != leg.origin or prev_end > leg.start:
                    rejected.append(f"{rid} · не успевает к месту рейса")
                approach = prev_end
            else:
                approach = leg.start - timedelta(hours=r.approach_h)
                latest = min(latest, approach - timedelta(hours=path.mobilize_h))
                if r.node != leg.origin and (
                    r.approach_to != leg.origin or r.approach_h <= 0
                ):
                    rejected.append(f"{rid} · подход к месту рейса не задан")
            positions[rid] = (leg.destination, leg.end)
            uses[rid] = (uses.get(rid, (approach,))[0], leg.end)
            if shipment.cargo not in r.cargoes:
                rejected.append(f"{rid} · груз несовместим")
            if approach < r.available.start or leg.end > r.available.end:
                rejected.append(f"{rid} · интервал вне доступности")
            volume_limit = floor(Decimal(str(r.capacity_m3)) * density)
            if volume_limit < requested_kg:
                limits.append(
                    f"{rid} · трюм {r.capacity_m3:g} м³ вмещает {volume_limit} кг"
                )
            kg = min(kg, volume_limit, r.capacity_kg)
    for rid, (start, end) in uses.items():
        others = [b for b in resources[rid].bookings if b.shipment_id != shipment.id]
        if any(overlaps(start, end, b) for b in [*others, *protected.get(rid, [])]):
            rejected.append(f"{rid} · занят в интервале подхода или работы")
    if previous_end > shipment.deadline or node != shipment.point:
        rejected.append("Конечная приёмка вне назначения или после срока")
    if as_of > latest:
        rejected.append("Прошёл срок мобилизации")
    if kg == 0 and requested_kg:
        rejected.append("Свободной вместимости нет")
    status = "excluded" if rejected else "conditional" if unknown else "feasible"
    if rejected:
        kg = 0
    return Option(
        id=path.id,
        label=path.label,
        status=status,
        kg=kg,
        volume_m3=float(Decimal(kg) / density),
        remaining_request_kg=requested_kg - kg,
        cost_rub=round(Decimal(kg) * Decimal(str(path.rate_rub_kg))),
        acceptance_at=previous_end,
        latest_start=latest,
        exposure=path.exposure,
        reasons=list(dict.fromkeys(rejected + unknown + limits)),
        actions=[
            Action.model_validate(leg.model_dump(include=set(Action.model_fields)))
            for leg in path.legs
        ],
    )

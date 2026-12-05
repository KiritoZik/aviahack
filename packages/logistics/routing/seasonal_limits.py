"""Section-specific limits from documents frozen in the decision input."""
from contracts.event_replan import EventLegLimit


def _road_permission(rows, end):
    orders = [r for r in rows if r.authority == "binding_order"]
    latest = max(((r.start, r.known_at) for r in orders), default=None)
    current = [r for r in orders if (r.start, r.known_at) == latest]
    expired = next((r for r in current if r.end is not None and r.end < end), None)
    if expired:
        return expired, "expired"
    summaries = [r for r in rows if r.authority == "status_summary" and (r.end is None or end <= r.end)
                 and (latest is None or r.start >= latest[0])]
    if summaries:
        last = max((r.start, r.known_at) for r in summaries)
        current += [r for r in summaries if (r.start, r.known_at) == last]
    closed = next((r for r in current if r.state == "closed"), None)
    if closed:
        return closed, "closed"
    ambiguous = next((r for r in current if r.state == "ambiguous"), None)
    if ambiguous:
        return ambiguous, "ambiguous"
    opens = [r for r in current if r.state == "open" and r.gross_limit_kg]
    if opens:
        return min(opens, key=lambda x: (x.gross_limit_kg, x.authority != "binding_order")), "open"
    return None, "unknown"


def road_limits(leg, trip, data, resources):
    notices = [r for r in data.seasonal_notices if leg.section_id and r.section_id == leg.section_id
               and r.known_at <= data.as_of and r.start < leg.end]
    boundaries = {leg.start, leg.end}
    for r in notices:
        boundaries.add(max(leg.start, r.start))
        if r.end and leg.start < r.end < leg.end:
            boundaries.add(r.end)
    points = sorted(boundaries)
    for start, end in zip(points, points[1:]):
        relevant = [r for r in notices if r.start <= start]
        doc, state = _road_permission(relevant, end)
        common = dict(segment=leg.segment, start=start, end=end, limit_kind="road",
                      known_at=doc.known_at if doc else None, source_ref=doc.source_ref if doc else None)
        vehicle = trip.road_vehicle
        if state == "closed":
            yield EventLegLimit(**common, status="observed", max_kg=0, reason=doc.restriction)
            continue
        if state == "expired":
            yield EventLegLimit(**common, status="unknown", reason="Срок последнего приказа истёк. Нужен актуальный допуск участка.")
            continue
        if state != "open":
            yield EventLegLimit(**common, status="unknown", reason=doc.restriction if doc else
                                "Нет подтверждённого открытия данного участка на интервал рейса")
            continue
        gross = doc.gross_limit_kg
        common["gross_limit_kg"] = gross
        if vehicle is None or any(axle.limit_kg is None for axle in vehicle.axles):
            yield EventLegLimit(**common, status="unknown", reason="Нужны масса состава и условия по каждой оси")
            continue
        empty = sum(axle.empty_kg for axle in vehicle.axles)
        common["empty_mass_kg"] = empty
        spacing = max((r.spacing_m or 0 for r in relevant if r.state == "open" and r.authority == "binding_order"), default=0)
        if spacing and vehicle.convoy_spacing_m is None:
            yield EventLegLimit(**common, status="unknown", reason=f"Не подтверждена дистанция {spacing} м")
            continue
        if spacing and vehicle.convoy_spacing_m < spacing:
            yield EventLegLimit(**common, status="scenario", max_kg=0, reason=f"Дистанция ниже требования {spacing} м")
            continue
        limits = [gross - empty, *(resources[r].capacity_kg for r in leg.resources)]
        for axle in vehicle.axles:
            if axle.empty_kg > axle.limit_kg:
                limits.append(0)
            elif axle.cargo_percent:
                limits.append((axle.limit_kg - axle.empty_kg) * 100 // axle.cargo_percent)
        payload = max(0, min(limits))
        yield EventLegLimit(**common, status="scenario", max_kg=payload,
                            reason=f"Полная масса по документу {gross} кг, состав без груза {empty} кг. "
                                   f"С учётом паспорта и осей доступно {payload} кг груза. {vehicle.source_ref}")


def air_admission_limit(leg, trip, data):
    clearance = next((
        row for row in data.seasonal_notices
        if trip.air_clearance_id is not None
        and row.release_id == trip.air_clearance_id and row.section_id == leg.section_id
        and row.measure == "air_dispatch_confirmation" and row.authority == "scenario_confirmation"
        and row.known_at <= data.as_of and row.start <= leg.start
        and row.end is not None and leg.end <= row.end and row.state == "open"
    ), None)
    return EventLegLimit(
        segment=leg.segment, start=leg.start, end=leg.end, limit_kind="air",
        status="scenario" if clearance else "unknown",
        source_ref=clearance.source_ref if clearance else None,
        known_at=clearance.known_at if clearance else None,
        reason=clearance.restriction if clearance else (
            "На весь интервал полёта нужны подтверждение учебного борта и допуск обеих площадок"
        ),
    )


def ice_admission_limits(leg, trip, data):
    notices = [r for r in data.seasonal_notices if leg.section_id and r.section_id == leg.section_id
               and r.authority == "official_forecast" and r.known_at <= data.as_of]
    latest = {}
    for notice in sorted(notices, key=lambda n: (n.known_at, n.release_id)):
        latest[notice.measure] = notice
    limits = []
    if trip.ice_admission and trip.ice_admission.phenomenon not in latest:
        limits.append(EventLegLimit(segment=leg.segment, start=leg.start, end=leg.end, limit_kind="ice",
                                   status="unknown", reason="Нет доступного прогноза явления на этом участке"))
    for notice in latest.values():
        rule = trip.ice_admission
        if notice.start >= leg.end:
            continue
        if notice.end is not None and leg.start >= notice.end:
            if rule and rule.phenomenon == notice.measure:
                limits.append(EventLegLimit(
                    segment=leg.segment, start=leg.start, end=leg.end, limit_kind="ice", status="unknown",
                    source_ref=notice.source_ref, known_at=notice.known_at,
                    reason="Окно начала явления прошло. Для последующего перехода нужно подтверждение состояния льда.",
                ))
            continue
        if rule is not None and rule.phenomenon != notice.measure:
            continue
        denied = rule is not None and rule.overlap == "exclude"
        reason = rule.source_ref if rule else "Требуется подтверждение допуска судна для этого явления"
        limits.append(EventLegLimit(
            segment=leg.segment, start=max(leg.start, notice.start), end=min(leg.end, notice.end or leg.end),
            source_ref=notice.source_ref, known_at=notice.known_at, limit_kind="ice",
            status="scenario" if denied else "unknown", max_kg=0 if denied else None,
            reason=f"{notice.restriction}. {reason}",
        ))
    return limits

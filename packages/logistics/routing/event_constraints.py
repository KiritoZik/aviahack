"""Translate dated reach evidence to joint load limits for a physical path."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from fractions import Fraction

from contracts.decision import Evidence, Leg, Path, Period, Resource
from contracts.event_replan import DepthCondition, EventLegLimit, EventReplanInput, EventTrip, OperatingScenario, ReachDepthEvent
from logistics.routing.seasonal_limits import air_admission_limit, ice_admission_limits, road_limits
from forecast.ice import ice_conflicts
from logistics.routing.paths import ResourceUse, overlaps, resource_uses


def fraction(value: int | float) -> Fraction:
    return Fraction(str(value))


@dataclass(frozen=True)
class PathLimits:
    path: Path
    max_kg: int
    max_m3: Fraction
    uses: dict[str, ResourceUse]
    latest_start: datetime
    limits: list[EventLegLimit]
    limiting_depth_index: int | None
    limiting_event: ReachDepthEvent | None
    blocked: bool

    conditional: bool
    unknown_depth: bool



def _covering(conditions: list[DepthCondition], leg: Leg) -> bool:
    cursor = leg.start
    for condition in sorted(conditions, key=lambda row: row.validity.start):
        if condition.validity.start > cursor:
            return False
        cursor = max(cursor, condition.validity.end)
        if cursor >= leg.end:
            return True
    return False


def _leg_conditions(
    scenario: OperatingScenario | None, leg: Leg, as_of: datetime,
) -> list[DepthCondition]:
    return [
        item for item in (scenario.conditions if scenario else [])
        if item.known_at <= as_of and item.segment == leg.segment and overlaps(leg.start, leg.end, item.validity)
    ]


def _known_soundings(data: EventReplanInput, leg: Leg) -> list[ReachDepthEvent]:
    return [
        item for item in data.events
        if item.segment == leg.segment and max(item.known_at, item.measured_at) <= data.as_of
        and overlaps(leg.start, leg.end, item.validity)
    ]


def _sounding_order(item: ReachDepthEvent):
    return item.known_at, item.measured_at, item.event_id


def _depth_conditions(conditions: list[DepthCondition]) -> list[DepthCondition]:
    return [item for item in conditions if item.depth_cm is not None and item.status != "unknown"]


def _forecast_order(item: DepthCondition):
    return item.depth_cm, item.known_at, item.source_ref


def _whole_leg_depth(
    data: EventReplanInput, trip: EventTrip, leg: Leg, conditions: list[DepthCondition],
) -> tuple[ReachDepthEvent | None, DepthCondition | None, Fraction | None]:
    """Historical v2/v3 assessment used for exact replay of stored runs."""
    event = max(_known_soundings(data, leg), key=_sounding_order, default=None)
    measured = None
    if event and event.validity.start <= leg.start and leg.end <= event.validity.end:
        measured = fraction(event.depth_cm)
    elif not event and trip.use_scenario_depth and leg.depth_m is not None:
        measured = fraction(leg.depth_m) * 100
    depths = _depth_conditions(conditions)
    if measured is None:
        return event, None, None
    if depths and _covering(depths, leg):
        forecast = min(depths, key=_forecast_order)
        if fraction(forecast.depth_cm) < measured:
            return event, forecast, fraction(forecast.depth_cm)
    return event, None, measured


def _depth_intervals(data: EventReplanInput, trip: EventTrip, leg: Leg, conditions: list[DepthCondition]):
    soundings = _known_soundings(data, leg)
    # Passport rows describe the same fallback already attached to this leg.
    forecasts = _depth_conditions([item for item in conditions if not item.passport_depth])
    boundaries = {leg.start, leg.end}
    for item in [*soundings, *forecasts]:
        boundaries.update((max(leg.start, item.validity.start), min(leg.end, item.validity.end)))
    ordered = sorted(boundaries)
    scenario_depth = fraction(leg.depth_m) * 100 if trip.use_scenario_depth and leg.depth_m is not None else None
    for start, end in zip(ordered, ordered[1:]):
        event = max(
            (item for item in soundings if item.validity.start <= start and end <= item.validity.end),
            key=_sounding_order, default=None,
        )
        basis = fraction(event.depth_cm) if event else scenario_depth
        forecast = min(
            (item for item in forecasts if item.validity.start <= start and end <= item.validity.end),
            key=_forecast_order, default=None,
        )
        if basis is None or forecast is None:
            yield start, end, event, forecast, basis
        elif fraction(forecast.depth_cm) < basis:
            yield start, end, event, forecast, fraction(forecast.depth_cm)
        else:
            yield start, end, event, None, basis


def _curve(trip: EventTrip, resource: str) -> tuple[Fraction, Fraction]:
    empty, full = trip.draft_curves.get(resource, (trip.empty_draft_cm, trip.full_draft_cm))
    return fraction(empty), fraction(full)


def required_depth_cm(trip: EventTrip, leg: Leg, resources: dict[str, Resource], kg: int) -> Fraction:
    drafts = []
    for rid in leg.resources:
        empty, full = _curve(trip, rid)
        capacity = resources[rid].capacity_kg
        drafts.append(empty + (full - empty) * kg / capacity if capacity else full)
    return max(drafts) + fraction(leg.margin_m) * 100


def _draft_capacity(
    trip: EventTrip, leg: Leg, resources: dict[str, Resource], depth: Fraction,
) -> int:
    available = depth - fraction(leg.margin_m) * 100
    capacities = []
    for rid in leg.resources:
        empty, full = _curve(trip, rid)
        capacity = resources[rid].capacity_kg
        capacity_by_depth = capacity
        if available < empty:
            capacity_by_depth = 0
        elif full > empty:
            capacity_by_depth = int((available - empty) * capacity / (full - empty))
        capacities.append(min(capacity, capacity_by_depth))
    return min(capacities)


def _interval(leg: Leg, start: datetime, end: datetime) -> dict:
    bounds = {"segment": leg.segment, "start": start, "end": end}
    if (start, end) != (leg.start, leg.end):
        bounds.update(leg_start=leg.start, leg_end=leg.end)
    return bounds


def _wind_gaps(wind: list[DepthCondition], leg: Leg):
    cursor = leg.start
    for item in sorted(wind, key=lambda row: row.validity.start):
        if cursor < item.validity.start:
            yield cursor, item.validity.start
        cursor = max(cursor, item.validity.end)
    if cursor < leg.end:
        yield cursor, leg.end


def _environmental_limits(
    leg: Leg, conditions: list[DepthCondition], reports: list[Evidence],
    required_wind: DepthCondition | None, *, original: Leg, legacy_explanations: bool,
) -> tuple[list[EventLegLimit], bool]:
    limits = []
    blocked = False
    for item in conditions:
        bounds = (_interval(leg, leg.start, leg.end) if legacy_explanations else
                  _interval(original, max(leg.start, item.validity.start), min(leg.end, item.validity.end)))
        common = dict(**bounds, source_ref=item.source_ref, known_at=item.known_at, status=item.status)
        if item.wind_m_s is not None and item.wind_limit_m_s is not None:
            over_limit = item.wind_m_s > item.wind_limit_m_s
            blocked |= over_limit
            limits.append(EventLegLimit(
                **(common | {"source_ref": item.wind_source_ref or item.source_ref}),
                limit_kind="wind", max_kg=0 if over_limit else None,
                reason=f"Ветер {item.wind_m_s:.1f} м/с при учебном пределе {item.wind_limit_m_s:.1f} м/с",
            ))
        if item.ice_status == "limited":
            blocked = True
            limits.append(EventLegLimit(
                **common, limit_kind="ice", max_kg=0,
                reason=item.ice_reason or "Ограничение ледовой обстановки пересекает время рейса",
            ))
    if required_wind is not None:
        wind = [item for item in conditions if item.wind_m_s is not None and item.wind_limit_m_s is not None]
        if legacy_explanations:
            if not _covering(wind, leg):
                limits.append(EventLegLimit(
                    segment=leg.segment, start=leg.start, end=leg.end, limit_kind="wind",
                    source_ref=required_wind.source_ref, known_at=required_wind.known_at, status="unknown",
                    reason="Для проверки учебного предела нужен прогноз ветра на весь интервал перехода",
                ))
        else:
            limits.extend(EventLegLimit(
                **_interval(original, start, end), limit_kind="wind", status="unknown",
                reason="Нет прогноза ветра на этот интервал для проверки учебного предела",
            ) for start, end in _wind_gaps(wind, leg))
    for report in reports:
        messages = ice_conflicts([report], leg)
        limits.extend(EventLegLimit(
            segment=leg.segment, start=leg.start, end=leg.end, limit_kind="ice",
            source_ref=report.source_ref, known_at=report.known_at,
            status="unknown", reason=message,
        ) for message in messages)
    return limits, blocked


def assess_path(
    data: EventReplanInput,
    trip: EventTrip,
    resources: dict[str, Resource],
    scenario: OperatingScenario | None,
    *,
    remaining_only: bool = False,
    legacy_full_leg_depth: bool = False,
    legacy_explanations: bool = False,
) -> PathLimits:
    if not legacy_full_leg_depth and scenario is not None and scenario.known_at > data.as_of:
        scenario = None
    uses = resource_uses(trip.path, resources)
    preparation = timedelta(hours=trip.path.mobilize_h)
    latest = min(trip.path.legs[0].start, *(use.start for use in uses.values())) - preparation
    reports = [
        item for item in data.reports
        if item.kind != "historical_outcome" and max(item.known_at, item.issued_at) <= data.as_of
    ]
    limits, assessed_legs = [], []
    capacities = [resources[rid].capacity_kg for rid in uses]
    volumes = [fraction(resources[rid].capacity_m3) for rid in uses]
    depth_rows: list[tuple[int, ReachDepthEvent | None]] = []
    legacy_event = None
    required_winds = {
        row.segment: row for row in (scenario.conditions if scenario else [])
        if row.known_at <= data.as_of and row.wind_limit_m_s is not None
    }
    if trip.reserve_preparation and preparation:
        for rid, use in uses.items():
            ready = use.start - preparation
            resource = resources[rid]
            if not remaining_only and (ready < resource.available.start or any(
                overlaps(ready, use.start, booking) for booking in resource.bookings
            )):
                limits.append(EventLegLimit(
                    segment=resource.carrier, start=ready, end=use.start, limit_kind="resource",
                    status="scenario", max_kg=0, source_ref=trip.source_ref,
                    reason="Ресурс недоступен в интервал подготовки к рейсу",
                ))
            uses[rid] = replace(use, start=ready)
    for outage in data.disruptions:
        use = uses.get(outage.resource_id)
        if use is None or outage.known_at > data.as_of:
            continue
        preparation_start = use.start if trip.reserve_preparation else use.start - preparation
        start = max(preparation_start, outage.validity.start)
        if remaining_only:
            start = max(start, data.as_of)
        end = min(use.end, outage.validity.end)
        if start < end:
            name = resources[outage.resource_id].carrier
            limits.append(EventLegLimit(
                segment=name, start=start, end=end, limit_kind="resource",
                status="scenario" if outage.availability_basis == "replay_clock" else "observed",
                known_at=outage.known_at, source_ref=outage.source_ref, max_kg=0,
                reason="Отказ ресурса пересекает подготовку, подход или выполнение рейса",
            ))
    blocked = bool(limits)
    for original in trip.path.legs:
        if remaining_only and original.end <= data.as_of:
            continue
        leg = (original.model_copy(update={"start": data.as_of})
               if remaining_only and original.start < data.as_of and original.operation in {"sail", "transport"}
               else original)
        common = dict(segment=leg.segment, start=leg.start, end=leg.end)
        if leg.operation == "transfer":
            transfer_kg = None
            if leg.transfer_kg_h is not None:
                seconds = fraction((leg.end - leg.start).total_seconds())
                transfer_kg = int(fraction(leg.transfer_kg_h) * seconds / 3600)
                capacities.append(transfer_kg)
            limits.append(EventLegLimit(
                **common, limit_kind="transfer", max_kg=transfer_kg,
                source_ref=trip.source_ref, status="scenario" if transfer_kg is not None else "unknown",
                reason=f"Мощность перевалки за окно {transfer_kg:g} кг" if transfer_kg is not None
                else "Мощность перевалки не подтверждена",
            ))
        if leg.operation == "transport" and leg.mode == "road":
            for limit in road_limits(leg, trip, data, resources):
                limits.append(limit)
                if limit.max_kg is not None:
                    capacities.append(limit.max_kg)
                    blocked |= limit.max_kg == 0
        if leg.operation == "transport" and leg.mode == "air":
            limits.append(air_admission_limit(leg, trip, data))
            wind = required_winds.get(leg.segment)
            weather, denied = _environmental_limits(
                leg, _leg_conditions(scenario, leg, data.as_of), [], wind,
                original=original, legacy_explanations=legacy_explanations,
            )
            if wind is None:
                weather.append(EventLegLimit(
                    **common, limit_kind="wind", status="unknown",
                    reason="Требуется учебный прогноз ветра на весь интервал полёта",
                ))
            limits.extend(weather)
            blocked |= denied
        if leg.operation != "sail":
            assessed_legs.append(leg)
            continue
        conditions = _leg_conditions(scenario, leg, data.as_of)
        draft = required_depth_cm(trip, leg, resources, 0)
        margin = fraction(leg.margin_m) * 100
        if legacy_full_leg_depth:
            intervals = [(leg.start, leg.end, *_whole_leg_depth(data, trip, leg, conditions))]
        else:
            intervals = _depth_intervals(data, trip, leg, conditions)
        leg_depths = []
        for start, end, event, forecast, depth in intervals:
            if legacy_explanations and event and (legacy_event is None or event.known_at > legacy_event.known_at):
                legacy_event = event
            leg_depths.append(depth)
            upper_depth = depth if depth is not None or forecast is None else fraction(forecast.depth_cm)
            max_kg = _draft_capacity(trip, leg, resources, upper_depth) if upper_depth is not None else None
            if max_kg is not None:
                capacities.append(max_kg)
                if not legacy_full_leg_depth:
                    blocked |= upper_depth < draft
            source = forecast.source_ref if forecast else event.source_ref if event else trip.source_ref
            known_at = forecast.known_at if forecast else event.known_at if event else data.manifest.known_at
            status = forecast.status if forecast else "observed" if event else "scenario"
            if depth is not None:
                reason = (f"Глубина {float(depth):g} см, запас под килем {float(margin):g} см, "
                          f"предел массы по осадке {max_kg // data.unit_kg * data.unit_kg:g} кг")
            elif legacy_full_leg_depth:
                reason = "Нет промера, покрывающего весь интервал перехода"
            else:
                reason = ("Нет промера или разрешённой глубины из паспорта плеча на этот период"
                          if trip.use_scenario_depth else "Нет обязательного промера на этот период перехода")
                if forecast is None:
                    source, known_at = None, None
                else:
                    reason += (f". Прогноз {forecast.depth_cm:g} см ограничивает допустимую массу "
                               f"величиной {max_kg:g} кг")
            depth_rows.append((len(limits), event))
            limits.append(EventLegLimit(
                **_interval(leg if legacy_full_leg_depth else original, start, end), limit_kind="depth", max_kg=max_kg,
                depth_cm=float(depth) if depth is not None else None,
                required_depth_cm=float(draft), margin_cm=float(margin),
                spare_cm=float(depth - draft) if depth is not None else None,
                source_ref=source, known_at=known_at, status=status if depth is not None else "unknown",
                reason=reason,
            ))
        environmental, denied = _environmental_limits(
            leg, conditions, reports, required_winds.get(leg.segment),
            original=original, legacy_explanations=legacy_explanations,
        )
        if trip.ice_admission and not required_winds.get(leg.segment):
            environmental.append(EventLegLimit(segment=leg.segment, start=leg.start, end=leg.end,
                                                limit_kind="wind", status="unknown",
                                                reason="Нет доступного погодного сценария для этого перехода"))
        ice = ice_admission_limits(leg, trip, data)
        blocked |= denied or any(limit.max_kg == 0 for limit in ice)
        limits.extend([*environmental, *ice])
        depth = None if None in leg_depths else min(leg_depths)
        assessed_legs.append(leg.model_copy(update={
            "draft_m": float((draft - margin) / 100),
            "depth_m": float(depth / 100) if depth is not None else None,
        }))
    # Keep the winning interval and its supporting observation together, including ties.
    depth_index, sounding = min(
        (row for row in depth_rows if limits[row[0]].max_kg is not None),
        key=lambda row: limits[row[0]].max_kg, default=(None, None),
    )
    return PathLimits(
        path=trip.path.model_copy(update={"legs": assessed_legs}), max_kg=min(capacities),
        max_m3=min(volumes), uses=uses, latest_start=latest,
        limits=limits, limiting_depth_index=depth_index, blocked=blocked,
        limiting_event=legacy_event if legacy_explanations else sounding,
        conditional=any(limit.status == "unknown" for limit in limits) or any(
            leg.window is None for leg in assessed_legs
        ),
        unknown_depth=any(limit.limit_kind == "depth" and limit.status == "unknown" for limit in limits),
    )


def reservations_overlap(first: ResourceUse, second: ResourceUse) -> bool:
    early, late = sorted((first, second), key=lambda use: use.start)
    return early.end > late.start or early.destination != late.origin


def common_path_conflict(first: PathLimits, second: PathLimits) -> bool:
    return any(reservations_overlap(first.uses[rid], second.uses[rid]) for rid in first.uses.keys() & second.uses.keys())


def measure_protected_periods(data: EventReplanInput) -> dict[str, list[Period]]:
    protected = {}
    for move in data.locked_moves:
        if move.reservations:
            for reservation in move.reservations:
                protected.setdefault(reservation.resource_id, []).append(Period(start=reservation.start, end=reservation.end))
        elif move.latest_start < move.acceptance_at:
            protected.setdefault(move.resource_id, []).append(Period(start=move.latest_start, end=move.acceptance_at))
    return protected

from datetime import UTC as utc_timezone, datetime, time, timedelta

from contracts.decision import UTC, Bundle, Mass, Record, Snapshot, TimingBasis
from forecast.river import DAILY_DEPTH_FORECAST
from pydantic import Field

from arcticflow.monitoring.snapshot import snapshot


class DiagnosticReading(Record):
    at: UTC
    due_kg: Mass | None = None
    accepted_kg: Mass | None = None
    gap_kg: Mass | None = None
    shortfall_kg: Mass | None = None
    deadline: UTC | None = None
    hours_to_deadline: float | None = None
    latest_start: UTC | None = None
    hours_to_latest_start: float | None = None
    timing_basis: TimingBasis | None = Field(default=None, exclude_if=lambda value: value is None)
    mobilization_kg: Mass | None = None
    source_ref: str | None = None
    source_known_at: UTC | None = None
    basis: str | None = None


class BasinSummary(Record):
    scope: str
    as_at: UTC
    known_at: UTC
    source_ref: str
    quality: str
    plan_minus_delivered_t: float
    shipped_minus_delivered_t: float


class Diagnostics(Record):
    manifest_known_at: UTC | None = None
    current: DiagnosticReading
    days: list[DiagnosticReading]
    first_signal: DiagnosticReading | None
    basin_summaries: list[BasinSummary]


def describe(view: Snapshot) -> DiagnosticReading:
    risk = view.risk
    row = DiagnosticReading(
        at=view.as_of,
        due_kg=view.totals.due_kg,
        accepted_kg=view.totals.accepted_kg,
        gap_kg=view.totals.gap_kg,
    )
    if risk is None:
        return row
    row.shortfall_kg = risk.shortfall_kg
    row.deadline = risk.deadline
    row.hours_to_deadline = (risk.deadline - view.as_of).total_seconds() / 3600
    row.latest_start = risk.latest_start
    row.hours_to_latest_start = risk.slack_h
    row.timing_basis = risk.timing_basis
    row.mobilization_kg = max(
        (option.kg for option in risk.options if option.status == "feasible" and option.latest_start == risk.latest_start),
        default=None,
    )
    reports = [report for report in view.evidence if report.source_ref in risk.source_refs and report.segment == risk.segment]
    source = max(reports, key=lambda report: (report.measure == DAILY_DEPTH_FORECAST, report.known_at), default=None)
    if source:
        row.source_ref = source.source_ref
        row.source_known_at = source.known_at
    row.basis = " · ".join(risk.baseline.reasons[:2]) or None
    return row


def summarize_basins(bundle: Bundle, as_of: datetime) -> list[BasinSummary]:
    profiles = {}
    for fact in bundle.published_facts:
        if max(fact.as_at, fact.known_at) <= as_of:
            key = (fact.scope, fact.as_at, fact.known_at, fact.source_ref)
            profiles.setdefault(key, {}).setdefault(fact.measure, []).append(fact)
    summaries = []
    for (scope, as_at, known_at, source), metrics in profiles.items():
        required = ("План", "Отгружено", "Доставлено")
        if any(len(metrics.get(name, [])) != 1 for name in required):
            continue
        plan, shipped, delivered = (metrics[name][0] for name in required)
        summaries.append(BasinSummary(
            scope=scope, as_at=as_at, known_at=known_at, source_ref=source,
            quality=delivered.quality,
            plan_minus_delivered_t=plan.value_t - delivered.value_t,
            shipped_minus_delivered_t=shipped.value_t - delivered.value_t,
        ))
    return summaries


def diagnose(bundle: Bundle, as_of: datetime, point: str, cargo: str) -> Diagnostics:
    summaries = summarize_basins(bundle, as_of)
    if as_of < bundle.known_at:
        midnight = datetime.combine(as_of.date(), time.min, utc_timezone)
        earliest = min(7, midnight.toordinal() - 1)
        days = [DiagnosticReading(at=midnight - timedelta(days=offset)) for offset in range(earliest, -1, -1)]
        return Diagnostics(current=DiagnosticReading(at=as_of), days=days, first_signal=None, basin_summaries=summaries)

    current_view = snapshot(bundle, as_of, point, cargo)
    current = describe(current_view)
    shipment = bundle.shipment
    if (point, cargo) != (shipment.point, shipment.cargo):
        return Diagnostics(current=current, days=[], first_signal=None, basin_summaries=summaries)

    # Show the eight UTC dates up to the delivery deadline. No status is inferred
    # for days when the scenario or the route evidence was unavailable.
    start = datetime.combine(shipment.deadline.date() - timedelta(days=7), time.min, utc_timezone)
    through = min(shipment.deadline, as_of)
    day_count = max(0, (through.date() - start.date()).days + 1)
    days = [start + timedelta(days=index) for index in range(day_count)]
    cache = {as_of: current}

    def at(moment: datetime) -> DiagnosticReading:
        if moment not in cache:
            cache[moment] = describe(snapshot(bundle, moment, point, cargo)) if bundle.known_at <= moment else DiagnosticReading(at=moment)
        return cache[moment]

    # Include changes between midnight samples, notably sources published later
    # in the day. The first alert is never assigned to the observation date itself.
    moments = {through, bundle.known_at, *days}
    for plan in bundle.plans:
        if (plan.point, plan.cargo) == (point, cargo):
            moments.add(plan.known_at)
            moments.update(plan.schedule)
    moments.update(max(item.known_at, item.issued_at) for item in bundle.evidence)
    moments.update(reading.known_at for series in bundle.hydro for reading in series.readings)
    moments.update(max(item.known_at, item.occurred_at) for item in bundle.receipts if (item.point, item.cargo) == (point, cargo))
    if current_view.risk is not None:
        moments.add(current_view.risk.baseline.latest_start + timedelta(microseconds=1))
    first = next(
        (reading for moment in sorted(moments) if max(start, bundle.known_at) <= moment <= through
         and (reading := at(moment)).shortfall_kg is not None and reading.shortfall_kg > 0),
        None,
    )
    return Diagnostics(current=current, days=[at(day) for day in days], first_signal=first, basin_summaries=summaries)

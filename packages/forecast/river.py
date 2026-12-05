"""Daily levels and fairway depths, in cm. All fitting uses previously known labels."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from heapq import heappop, heappush
from math import ceil, isfinite
from typing import Literal

from contracts.decision import (
    Evidence,
    ForecastDay,
    HydroReading,
    PassageDepthEstimate,
    Path,
    Period,
    ReachSeries,
)

DAY = timedelta(days=1)
HORIZONS = range(1, 8)
WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)
MIN_CALIBRATION_CASES = 8
DAILY_DEPTH_FORECAST = "Глубина на лимитирующем участке"
DAILY_DEPTH_OBSERVATION = "Суточный промер глубины"


@dataclass(frozen=True)
class Prediction:
    value: float
    lower: float | None
    weight: float
    n: int
    mae: float | None
    persistence_mae: float | None
    errors_by_origin: dict[date, float] = field(default_factory=dict)


def calculate(
    readings: dict[date, HydroReading],
    origin: date,
    horizon: int,
    as_of: datetime,
    tz: timezone,
    target: Literal["level_cm", "depth_cm"],
) -> Prediction | None:
    """Replay forecasts and persistence on equal dates using publication times."""

    def value(reading: HydroReading) -> float | None:
        raw = getattr(reading, target)
        return raw if raw is not None and isfinite(raw) else None

    def normalize(estimate: float) -> float:
        return round(max(0, estimate) if target == "depth_cm" else estimate, 1)

    def candidates(
        day: date, cutoff: datetime, current: float
    ) -> tuple[list[float], bool]:
        recent = readings[day].level_cm
        older = readings.get(day - 3 * DAY)
        if (
            recent is None
            or not isfinite(recent)
            or older is None
            or older.level_cm is None
            or not isfinite(older.level_cm)
            or older.known_at > cutoff
        ):
            return [normalize(current)] * len(WEIGHTS), False
        trend = horizon * (recent - older.level_cm) / 3
        return [normalize(current + weight * trend) for weight in WEIGHTS], True

    current = value(readings[origin])
    if current is None:
        return None

    losses = [0.0] * len(WEIGHTS)
    adaptive_loss = 0.0
    errors: dict[date, float] = {}
    pending: list[tuple[datetime, date, float, list[float], int, int]] = []

    def score_available(cutoff: datetime) -> None:
        nonlocal adaptive_loss
        while pending and pending[0][0] <= cutoff:
            _, past_origin, actual, estimates, adaptive, chosen = heappop(pending)
            errors[past_origin] = float(
                Decimal(str(estimates[chosen])) - Decimal(str(actual))
            )
            adaptive_loss += abs(estimates[adaptive] - actual)
            for index, estimate in enumerate(estimates):
                losses[index] += abs(estimate - actual)

    def choose() -> tuple[int, int]:
        adaptive = (
            min(range(len(WEIGHTS)), key=losses.__getitem__)
            if len(errors) >= MIN_CALIBRATION_CASES
            else 0
        )
        # Keep scoring the adaptive candidate during fallback, so it can recover prospectively.
        return adaptive, adaptive if adaptive_loss <= losses[0] else 0

    # A delayed older reading can inform a later forecast, but never becomes its origin.
    latest = date.min
    history = sorted(
        readings.values(),
        key=lambda reading: (reading.known_at, -reading.day.toordinal()),
    )
    for reading in history:
        day, issued = reading.day, reading.known_at
        if day <= latest or not 0 <= (issued.astimezone(tz).date() - day).days <= 1:
            continue
        latest = day
        actual = readings.get(day + horizon * DAY)
        previous = value(reading)
        if (
            day >= origin
            or previous is None
            or actual is None
            or actual.known_at <= issued
        ):
            continue
        actual_value = value(actual)
        if actual_value is None:
            continue
        score_available(issued)
        estimates, _ = candidates(day, issued, previous)
        adaptive, chosen = choose()
        heappush(
            pending, (actual.known_at, day, actual_value, estimates, adaptive, chosen)
        )

    score_available(as_of)
    estimates, has_trend = candidates(origin, as_of, current)
    _, chosen = choose()
    n = len(errors)
    estimate = estimates[chosen]
    # Empirical adjustment for past overprediction, with no nominal coverage guarantee.
    allowance = (
        max(0, sorted(errors.values())[ceil(0.8 * n) - 1])
        if n >= MIN_CALIBRATION_CASES
        else None
    )
    lower = (
        normalize(estimate - allowance)
        if target == "depth_cm" and allowance is not None
        else None
    )
    return Prediction(
        estimate,
        lower,
        WEIGHTS[chosen] if has_trend else 0,
        n,
        sum(map(abs, errors.values())) / n if n else None,
        losses[0] / n if n else None,
        errors if target == "depth_cm" else {},
    )


def passage_days(start: datetime, end: datetime, tz: timezone) -> Iterator[date]:
    day = start.astimezone(tz).date()
    last = (end - timedelta(microseconds=1)).astimezone(tz).date()
    while day <= last:
        yield day
        day += DAY


@dataclass
class PassageForecast:
    segment: str
    tz: timezone
    depths: dict[date, Prediction]
    reports: list[Evidence]

    def depth_for(self, start: datetime, end: datetime) -> float | None:
        bounds = []
        for day in passage_days(start, end, self.tz):
            pred = self.depths.get(day)
            if pred is None or pred.lower is None:
                return None
            bounds.append(pred.lower)
        return max(0, min(bounds)) / 100

    def depth_chance(
        self, days: list[date], required_cm: Decimal | None
    ) -> tuple[int | None, int]:
        """Score only historical releases with observed errors at every requested horizon."""
        predictions = [self.depths[day] for day in days if day in self.depths]
        if not predictions or len(predictions) != len(days):
            return None, 0
        origins = set(predictions[0].errors_by_origin).intersection(
            *(prediction.errors_by_origin for prediction in predictions[1:])
        )
        if required_cm is None or not origins:
            return None, len(origins)
        hits = sum(
            all(
                max(
                    0,
                    Decimal(str(prediction.value))
                    - Decimal(str(prediction.errors_by_origin[origin])),
                )
                >= required_cm
                for prediction in predictions
            )
            for origin in origins
        )
        return hits, len(origins)


def passage_depth_windows(
    paths: list[Path], forecasts: dict[str, PassageForecast]
) -> list[PassageDepthEstimate]:
    windows = []
    for path in paths:
        for leg in path.legs:
            water = forecasts.get(leg.segment)
            if water is None or leg.mode != "river" or leg.operation != "sail":
                continue
            days = list(passage_days(leg.start, leg.end, water.tz))
            required = (
                (Decimal(str(leg.draft_m)) + Decimal(str(leg.margin_m))) * 100
                if leg.draft_m is not None
                and isfinite(leg.draft_m)
                and isfinite(leg.margin_m)
                else None
            )
            hits, n = water.depth_chance(days, required)
            windows.append(
                PassageDepthEstimate(
                    segment=leg.segment,
                    path_id=path.id,
                    path_label=path.label,
                    start=leg.start,
                    end=leg.end,
                    first_date=days[0],
                    last_date=days[-1],
                    required_depth_cm=float(required) if required is not None else None,
                    probability=hits / n
                    if hits is not None and n >= MIN_CALIBRATION_CASES
                    else None,
                    matching_cases=hits,
                    calibration_cases=n,
                )
            )
    return windows


def forecast(series: ReachSeries, as_of: datetime) -> PassageForecast:
    tz = timezone(timedelta(hours=series.local_offset_h))
    result = PassageForecast(series.segment, tz, {}, [])
    today = as_of.astimezone(tz).date()
    known = {
        r.day: r
        for r in sorted(series.readings, key=lambda reading: reading.known_at)
        if r.day <= today and r.known_at <= as_of
    }
    if not known:
        return result
    origin = max(known)
    if (today - origin).days > 1:
        return result
    for target, measure in (
        ("level_cm", f"Уровень на посту {series.gauge}"),
        ("depth_cm", DAILY_DEPTH_FORECAST),
    ):
        texts = []
        days = []
        for h in HORIZONS:
            pred = calculate(known, origin, h, as_of, tz, target)
            if pred is None:
                continue
            target_day = origin + h * DAY
            lower = ""
            if target == "depth_cm":
                result.depths[target_day] = pred
                if pred.lower is not None:
                    lower = f" (осторожная {pred.lower:.0f})"
            days.append(
                ForecastDay(
                    day=target_day,
                    estimate_cm=pred.value,
                    cautious_cm=pred.lower,
                    historical_mae_cm=round(pred.mae, 1)
                    if pred.mae is not None
                    else None,
                    persistence_mae_cm=round(pred.persistence_mae, 1)
                    if pred.persistence_mae is not None
                    else None,
                    n=pred.n,
                )
            )
            texts.append(f"{target_day:%d.%m} — {pred.value:.0f}{lower}")
        if texts:
            start = datetime.combine(origin + DAY, datetime.min.time(), tz)
            details = (
                "Уровень отсчитан от нуля поста."
                if target == "level_cm"
                else "Для глубины в скобках указан сценарий с поправкой на прошлые ошибки. "
                "Он не задаёт вероятность прохода."
            )
            result.reports.append(
                Evidence(
                    kind="forecast",
                    segment=series.segment,
                    measure=measure,
                    unit="см",
                    value=", ".join(texts),
                    daily=days,
                    issued_at=as_of,
                    known_at=as_of,
                    period=Period(start=start, end=start + 7 * DAY),
                    source_ref=known[origin].source_ref,
                    quality=f"Расчёт «Северного Альянса» по РЕЧ-22 на {origin:%d.%m}. "
                    f"Даты по участку. {details} "
                    "MAE и инерция (последнее известное значение) рассчитаны на общих "
                    "прошлых датах того же горизонта в доступном архиве. "
                    "Если поправка по уровню по прошлым выпускам уступает инерции, используется инерция.",
                )
            )
    return result

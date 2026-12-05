"""Daily levels and fairway depths, in cm. All fitting uses previously known labels."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import ceil

from contracts.decision import Evidence, ForecastDay, Period, ReachSeries

DAY = timedelta(days=1)
HORIZONS = range(1, 8)
WEIGHTS = (0.0, 0.25, 0.5, 0.75, 1.0)


@dataclass(frozen=True)
class Prediction:
    value: float
    lower: float | None
    weight: float
    n: int
    mae: float | None
    persistence_mae: float | None


def calculate(values: dict[date, float], levels: dict[date, float], origin: date,
              horizon: int) -> Prediction | None:
    """Fit the response of this target to the last three days' gauge trend.

    Compare candidates by absolute error. Past one-sided errors come from
    sequential forecasts, with labels becoming available only at their target date.
    """
    if origin not in values or horizon not in HORIZONS:
        return None

    def change(d):
        if d not in levels or d - 3 * DAY not in levels:
            return None
        return horizon * (levels[d] - levels[d - 3 * DAY]) / 3

    losses = [0.0] * len(WEIGHTS)
    errors = []
    scheduled = {}
    n = 0
    for d in sorted(day for day in values if day <= origin):
        if d in scheduled:
            candidates, chosen = scheduled.pop(d)
            errors.append(candidates[chosen] - values[d])
            for i, candidate in enumerate(candidates):
                losses[i] += abs(candidate - values[d])
            n += 1
        trend = change(d)
        chosen = min(range(len(WEIGHTS)), key=losses.__getitem__) if n >= 8 else 0
        if d == origin:
            value = values[d] + WEIGHTS[chosen] * (trend or 0)
            # Empirical 80th percentile of overprediction; an operational stress case.
            allowance = max(0, sorted(errors)[ceil(.8*n)-1]) if n >= 8 else None
            return Prediction(value, value - allowance if allowance is not None else None,
                              WEIGHTS[chosen] if trend is not None else 0, n,
                              sum(map(abs, errors)) / n if n else None,
                              losses[0] / n if n else None)
        if trend is not None:
            scheduled[d + horizon * DAY] = (
                [values[d] + weight * trend for weight in WEIGHTS], chosen
            )
    return None


@dataclass
class PassageForecast:
    segment: str
    tz: timezone
    depths: dict[date, Prediction]
    reports: list[Evidence]

    def depth_for(self, start: datetime, end: datetime) -> float | None:
        day = start.astimezone(self.tz).date()
        last = (end - timedelta(microseconds=1)).astimezone(self.tz).date()
        bounds = []
        while day <= last:
            pred = self.depths.get(day)
            if pred is None or pred.lower is None:
                return None
            bounds.append(pred.lower)
            day += DAY
        return max(0, min(bounds)) / 100


def forecast(series: ReachSeries, as_of: datetime) -> PassageForecast:
    tz = timezone(timedelta(hours=series.local_offset_h))
    result = PassageForecast(series.segment, tz, {}, [])
    known = {r.day: r for r in series.readings if r.known_at <= as_of}
    if not known:
        return result
    origin = max(known)
    if (as_of.astimezone(tz).date() - origin).days > 1:
        return result
    levels = {d: r.level_cm for d, r in known.items() if r.level_cm is not None}
    depths = {d: r.depth_cm for d, r in known.items() if r.depth_cm is not None}
    for values, measure in ((levels, f"Уровень на посту {series.gauge}"),
                            (depths, "Глубина на лимитирующем участке")):
        texts = []
        days = []
        for h in HORIZONS:
            pred = calculate(values, levels, origin, h)
            if pred is None:
                continue
            target = origin + h * DAY
            lower = ""
            if values is depths:
                result.depths[target] = pred
                if pred.lower is not None:
                    lower = f" (осторожная {max(0, pred.lower):.0f})"
            days.append(ForecastDay(
                day=target, estimate_cm=round(max(0, pred.value) if values is depths else pred.value, 1),
                cautious_cm=round(max(0, pred.lower), 1) if values is depths and pred.lower is not None else None,
                historical_mae_cm=round(pred.mae, 1) if pred.mae is not None else None,
                persistence_mae_cm=round(pred.persistence_mae, 1) if pred.persistence_mae is not None else None,
                n=pred.n,
            ))
            texts.append(f"{target:%d.%m} — {pred.value:.0f}{lower}")
        if texts:
            start = datetime.combine(origin + DAY, datetime.min.time(), tz)
            result.reports.append(Evidence(
                kind="forecast", segment=series.segment, measure=measure, unit="см",
                value=", ".join(texts), daily=days, issued_at=as_of, known_at=as_of,
                period=Period(start=start, end=start + 7 * DAY),
                source_ref=known[origin].source_ref,
                quality=f"Расчёт ArcticFlow по РЕЧ-22 на {origin:%d.%m}; "
                        "даты по участку. Уровень отсчитан от нуля поста. "
                        "Для глубины в скобках указан сценарий с поправкой на прошлые ошибки.",
            ))
    return result

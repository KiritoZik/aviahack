"""Chronological test of the deployed water models using the versioned public extracts."""

import argparse
import csv
import json
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
from math import sqrt
from pathlib import Path
from statistics import mean

from contracts.decision import Bundle, Evidence, ForecastDay, HydroReading, ReachSeries
from forecast.river import DAILY_DEPTH_FORECAST, DAILY_DEPTH_OBSERVATION, forecast
from forecast.stations import station_level_forecast
from forecast.water_quality import HorizonQuality, SeriesQuality, WaterQuality
from logistics.evaluation.replay import enough_depth

ROOT = Path(__file__).resolve().parents[1]
SCENARIOS = ROOT / "data/synthetic"
DEFAULT_EVIDENCE = ROOT / "docs/defense/evidence"
HORIZONS = (1, 3, 5)
CUTOFF = datetime(2026, 9, 22, tzinfo=UTC)
YANA = SCENARIOS / "yana-food-v2.json"
OUTCOMES = SCENARIOS / "yana-food-v2.outcomes.json"
INDIGIRKA = SCENARIOS / "demo-indigirka-coal-v1.json"
YANA_AVAILABILITY = (
    "Часовой пояс карточек РЕЧ-22 не подтверждён. Доступность принята с 00:00 UTC "
    "следующих суток. Даты промеров и уровней относятся к местному календарю (UTC+10)."
)


@dataclass(frozen=True)
class Series:
    key: str
    label: str
    field: str
    local_zone: timezone
    readings: list[HydroReading]
    held_out: dict[date, HydroReading]
    make_forecast: Callable[[datetime, bool], list[ForecastDay]]
    availability_basis: str


@dataclass(frozen=True)
class Pair:
    series: str
    lead_days: int
    origin: date
    issued_at: datetime
    target: date
    target_known_at: datetime
    actual_cm: float
    model_cm: float
    persistence_cm: float
    fixed_trend_cm: float
    lower_cm: float | None
    calibration_count: int
    actual_source: str
    origin_source: str


def load_series():
    yana = Bundle.model_validate_json(YANA.read_bytes())
    original = yana.hydro[0]
    zone = timezone(timedelta(hours=original.local_offset_h))
    late = {}
    for raw in json.loads(OUTCOMES.read_bytes()):
        label = Evidence.model_validate(raw)
        if label.segment == original.segment and label.measure == DAILY_DEPTH_OBSERVATION:
            day = label.period.start.astimezone(zone).date()
            late[day] = HydroReading(
                day=day, known_at=label.known_at, level_cm=None, depth_cm=float(label.value),
                source_ref=label.source_ref,
            )

    def reach_days(cutoff, clipped, field):
        reach = original
        if clipped:
            visible = [row for row in reach.readings if row.known_at <= cutoff and row.day <= cutoff.astimezone(zone).date()]
            reach = reach.model_copy(update={"readings": visible})
        result = forecast(reach, cutoff)
        report = next((r for r in result.reports
                       if (r.measure == DAILY_DEPTH_FORECAST) == (field == "depth_cm")), None)
        return report.daily if report and report.daily else []

    # The outer published-scenario date describes this training shipment. For
    # walk-forward evaluation the archived gauge was already reported earlier.
    indigirka = Bundle.model_validate_json(INDIGIRKA.read_bytes())
    archive = indigirka.station_levels
    replay = indigirka.model_copy(update={"known_at": min(b.known_at for b in archive.bulletins)})
    station_zone = timezone(timedelta(hours=archive.local_offset_h))

    def station_days(cutoff, clipped, point):
        source = replay
        if clipped:
            visible = [b for b in archive.bulletins if b.known_at <= cutoff and b.day <= cutoff.astimezone(station_zone).date()]
            source = replay.model_copy(update={"station_levels": archive.model_copy(update={"bulletins": visible})})
        result = station_level_forecast(source, cutoff, point, "audit")
        return result.forecast.daily if result.forecast and result.forecast.daily else []

    series = [
        Series("yana-level", "Яна · уровень Усть-Куйги", "level_cm", zone, original.readings, {},
               lambda cutoff, clipped: reach_days(cutoff, clipped, "level_cm"), YANA_AVAILABILITY),
        Series("yana-depth", "Яна · глубина № 1399", "depth_cm", zone, original.readings, late,
               lambda cutoff, clipped: reach_days(cutoff, clipped, "depth_cm"), YANA_AVAILABILITY),
    ]
    for point, gauge in archive.gauges.items():
        rows = [HydroReading(
            day=b.day, known_at=b.known_at, level_cm=b.levels_cm[point], depth_cm=None, source_ref=b.source_ref,
        ) for b in archive.bulletins if point in b.levels_cm]
        series.append(Series(
            point, f"Индигирка · уровень {gauge}", "level_cm", station_zone, rows, {},
            lambda cutoff, clipped, selected=point: station_days(cutoff, clipped, selected),
            archive.availability_basis,
        ))
    return yana, series


def audit_series(series: Series):
    measurements = {r.day: r for r in series.readings if getattr(r, series.field) is not None}
    # These extra outcomes are evaluation labels only. They are never appended
    # to the production code's input during the chronological replay.
    for day, label in series.held_out.items():
        if day in measurements:
            measured = measurements[day]
            assert (measured.depth_cm, measured.known_at) == (label.depth_cm, label.known_at)
    labels = series.held_out | measurements
    missing = Counter()
    pairs = []
    for origin in measurements.values():
        cutoff = origin.known_at
        today = cutoff.astimezone(series.local_zone).date()
        assert origin.day <= today
        visible = {r.day: r for r in series.readings if r.known_at <= cutoff and r.day <= today}
        assert max(visible) == origin.day and visible[origin.day] == origin
        production = series.make_forecast(cutoff, False)
        assert production == series.make_forecast(cutoff, True), (series.key, cutoff)
        by_date = {row.day: row for row in production}
        older = visible.get(origin.day - timedelta(days=3))
        trend = (origin.level_cm - older.level_cm) / 3 if (
            older and older.level_cm is not None and origin.level_cm is not None
        ) else 0
        previous = getattr(origin, series.field)
        for h in HORIZONS:
            target = origin.day + timedelta(days=h)
            actual = labels.get(target)
            prediction = by_date.get(target)
            if actual is None or actual.known_at <= cutoff or prediction is None:
                missing[h] += 1
                continue
            assert actual.known_at > cutoff
            trial = previous + 0.5 * h * trend
            pairs.append(Pair(
                series.key, h, origin.day, cutoff, target, actual.known_at,
                getattr(actual, series.field), prediction.estimate_cm, previous,
                round(max(0, trial) if series.field == "depth_cm" else trial, 1),
                prediction.cautious_cm, prediction.n, actual.source_ref, origin.source_ref,
            ))

    available_dates = [row.day for row in series.readings]
    return pairs, {
        "series": series.key, "label": series.label, "quantity": series.field,
        "operational_observations": len(measurements),
        "observation_start": min(measurements).isoformat(),
        "observation_end": max(measurements).isoformat(),
        "local_utc_offset_hours": series.local_zone.utcoffset(None).total_seconds() / 3600,
        "missing_values_in_export": len(available_dates) - len(measurements),
        "missing_calendar_days": (max(available_dates) - min(available_dates)).days + 1 - len(available_dates),
        "held_out_labels_after_export": len(series.held_out.keys() - measurements.keys()),
        "forecast_cutoffs_checked": len(measurements),
        "unscored_origin_counts": {h: missing[h] for h in HORIZONS},
    }


def error_metrics(values):
    return {"mae_cm": round(mean(abs(value) for value in values), 4),
            "rmse_cm": round(sqrt(mean(value ** 2 for value in values)), 4),
            "bias_cm": round(mean(values), 4)}


def false_clearance(rows, field, threshold):
    predicted = [row for row in rows if getattr(row, field) >= threshold]
    return {"false_clearances": sum(row.actual_cm < threshold for row in predicted),
            "predicted_clearances": len(predicted), "scored": len(rows)}


def summarize(pairs, thresholds):
    estimates = {
        label: error_metrics([getattr(row, field) - row.actual_cm for row in pairs])
        for label, field in (("live_model", "model_cm"), ("persistence", "persistence_cm"),
                             ("fixed_half_trend", "fixed_trend_cm"))
    }
    baseline, model = estimates["persistence"]["mae_cm"], estimates["live_model"]["mae_cm"]
    result = {
        "n": len(pairs), "target_start": min(p.target for p in pairs).isoformat(),
        "target_end": max(p.target for p in pairs).isoformat(), "estimators": estimates,
        "mae_gain_pct": round(100 * (baseline-model) / baseline, 2) if baseline else None,
    }
    if pairs[0].series == "yana-depth":
        cautious = [row for row in pairs if row.lower_cm is not None]
        result["depth_safety"] = {
            "center_overestimates": sum(row.model_cm > row.actual_cm for row in pairs),
            "center_overestimates_gt_10_cm": sum(row.model_cm - row.actual_cm > 10 for row in pairs),
            "lower_n": len(cautious),
            "lower_covered": sum(row.actual_cm >= row.lower_cm for row in cautious),
            "thresholds_cm": {
                int(threshold): {
                    "center": false_clearance(pairs, "model_cm", threshold),
                    "cautious": false_clearance(cautious, "lower_cm", threshold),
                } for threshold in thresholds
            },
        }
    return result


def quality_horizon(lead_days, rows, metrics):
    cautious = [row for row in rows if row.lower_cm is not None]
    estimates = metrics.get("estimators", {})
    return HorizonQuality(
        lead_days=lead_days,
        target_start=min((row.target for row in rows), default=None),
        target_end=max((row.target for row in rows), default=None),
        n=len(rows),
        mae_cm=estimates.get("live_model", {}).get("mae_cm"),
        persistence_mae_cm=estimates.get("persistence", {}).get("mae_cm"),
        overestimates=sum(row.model_cm > row.actual_cm for row in rows),
        overestimates_gt_10_cm=sum(row.model_cm - row.actual_cm > 10 for row in rows),
        lower_n=len(cautious),
        lower_covered=sum(row.actual_cm >= row.lower_cm for row in cautious),
        lower_start=min((row.target for row in cautious), default=None),
        lower_end=max((row.target for row in cautious), default=None),
    )


def threshold_errors(rows: list[Pair], field: str, required: Decimal) -> dict:
    allowed = []
    restricted = []
    for row in rows:
        observed_clearance = enough_depth(row.actual_cm, required)
        if enough_depth(getattr(row, field), required):
            allowed.append(observed_clearance)
        else:
            restricted.append(observed_clearance)
    return {
        "false_clearance": {"numerator": allowed.count(False), "denominator": len(allowed)},
        "false_restriction": {"numerator": restricted.count(True), "denominator": len(restricted)},
    }


def threshold_horizon(lead: int, pairs: list[Pair], cutoff_count: int, required: Decimal) -> dict:
    available = [row for row in pairs if row.series == "yana-depth" and row.lead_days == lead]
    comparable = [row for row in available if row.lower_cm is not None]
    adjustments = [round(row.model_cm - row.lower_cm, 1) for row in comparable]
    return {
        "lead_days": lead,
        "checked": len(comparable),
        "target_start": min((row.target.isoformat() for row in comparable), default=None),
        "target_end": max((row.target.isoformat() for row in comparable), default=None),
        "missing_pair": cutoff_count - len(available),
        "missing_adjustment": len(available) - len(comparable),
        "actual_below": sum(not enough_depth(row.actual_cm, required) for row in comparable),
        "adjustment_min_cm": min(adjustments, default=None),
        "adjustment_max_cm": max(adjustments, default=None),
        "adjusted": threshold_errors(comparable, "lower_cm", required),
        "persistence": threshold_errors(comparable, "persistence_cm", required),
        "center": threshold_errors(comparable, "model_cm", required),
    }


def depth_threshold_report(yana: Bundle, pairs: list[Pair], inventory: list[dict]) -> dict:
    shipment = yana.shipment
    path = shipment.baseline
    leg = next(leg for leg in path.legs if leg.segment == yana.hydro[0].segment
               and leg.mode == "river" and leg.operation == "sail")
    draft = Decimal(str(leg.draft_m)) * 100
    margin = Decimal(str(leg.margin_m)) * 100
    required = draft + margin
    audited = next(row for row in inventory if row["series"] == "yana-depth")
    return {
        "threshold": {
            "source": str(YANA.relative_to(ROOT)),
            "path_id": path.id,
            "path_label": path.label,
            "segment": leg.segment,
            "load_kg": shipment.mass_kg,
            "draft_cm": float(draft),
            "margin_cm": float(margin),
            "required_cm": float(required),
        },
        "horizons": [
            threshold_horizon(lead, pairs, audited["forecast_cutoffs_checked"], required)
            for lead in HORIZONS
        ],
    }


def published_quality(profiles, pairs, report):
    series = []
    for profile in profiles:
        first_observation = min(
            (row for row in profile.readings if getattr(row, profile.field) is not None),
            key=lambda row: row.day,
        )
        horizons = [
            quality_horizon(
                lead,
                [row for row in pairs if row.series == profile.key and row.lead_days == lead],
                report["metrics"].get(profile.key, {}).get(lead, {}),
            )
            for lead in HORIZONS
        ]
        series.append(SeriesQuality(
            id=profile.key, label=profile.label, quantity=profile.field,
            source="ФБУ «Администрация Ленского бассейна», РЕЧ-22",
            source_ref=first_observation.source_ref,
            availability_basis=profile.availability_basis,
            horizons=horizons,
        ))
    return WaterQuality(
        inputs_sha256=report["inputs_sha256"],
        forecast_code_sha256=report["forecast_code_sha256"],
        series=series,
    )


def control_profile(yana, series: Series):
    outcomes = series.held_out
    baseline = yana.shipment.baseline
    shallow = next(path for path in yana.shipment.alternatives if path.id == "yana-shallow")
    thresholds = {path.id: round(100 * (path.legs[0].draft_m + path.legs[0].margin_m), 1)
                  for path in (baseline, shallow)}
    predictions = series.make_forecast(CUTOFF, False)
    details = forecast(yana.hydro[0], CUTOFF).depths
    rows = []
    for prediction in predictions:
        label = outcomes.get(prediction.day)
        if label is not None:
            assert label.known_at > CUTOFF
        rows.append({
            "target": prediction.day.isoformat(), "model_cm": prediction.estimate_cm,
            "trend_weight": details[prediction.day].weight, "calibration_count": prediction.n,
            "lower_cm": prediction.cautious_cm, "actual_cm": label.depth_cm if label else None,
            "actual_known_at": label.known_at.isoformat() if label else None,
        })
    return {"as_of": CUTOFF.isoformat(), "thresholds_cm": thresholds, "days": rows}


def figures(output, profiles, pairs, metrics, control):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 10, "axes.spines.top": False,
        "axes.spines.right": False, "axes.grid": True, "grid.alpha": 0.22,
        "figure.facecolor": "white", "axes.labelcolor": "#142b42", "axes.titlecolor": "#142b42",
    })
    ink, sea, amber, slate = "#17405e", "#077f78", "#ad5921", "#617283"

    def save(fig, name):
        fig.savefig(output / name, dpi=150, bbox_inches="tight")
        plt.close(fig)

    fig, axs = plt.subplots(2, 2, layout="constrained", figsize=(12, 6.4))
    fig.suptitle("Прогноз на 3 суток и фактические наблюдения · сезон 2026", fontsize=16)
    for profile, ax in zip(profiles, axs.flat):
        rows = [p for p in pairs if p.series == profile.key and p.lead_days == 3]
        x, observed, predicted = [], [], []
        for row in rows:
            if x and row.target - x[-1] > timedelta(days=1):
                x.append(x[-1] + timedelta(days=1))
                observed.append(float("nan"))
                predicted.append(float("nan"))
            x.append(row.target)
            observed.append(row.actual_cm)
            predicted.append(row.model_cm)
        ax.plot(x, observed, color=ink, linewidth=1.6, marker=".", markersize=3, label="РЕЧ-22")
        ax.plot(x, predicted, color=sea, linewidth=1.7, linestyle="--", marker=".", markersize=3, label="Рабочий прогноз")
        ax.set_title(f"{profile.label} · {len(rows)} пар")
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
        ax.set_ylabel("см")
    axs[0, 0].legend(frameon=False, loc="best")
    save(fig, "water-01-forecast-vs-observed.png")

    fig, axs = plt.subplots(2, 2, layout="constrained", figsize=(12, 6.4))
    fig.suptitle("Ошибка рабочего прогноза по горизонтам", fontsize=16)
    for profile, ax in zip(profiles, axs.flat):
        rows = [metrics[profile.key][h] for h in HORIZONS]
        ax.plot(HORIZONS, [r["estimators"]["live_model"]["mae_cm"] for r in rows], color=sea,
                marker="o", label="MAE")
        ax.plot(HORIZONS, [r["estimators"]["live_model"]["rmse_cm"] for r in rows], color=amber,
                marker="s", label="RMSE")
        for h, row in zip(HORIZONS, rows):
            value = row["estimators"]["live_model"]["rmse_cm"]
            ax.annotate(f'{row["n"]} пар', (h, value), xytext=(0, 7), textcoords="offset points", ha="center",
                        fontsize=8, color=slate)
        ax.set_title(profile.label)
        ax.set_xticks(HORIZONS, ["1 сутки", "3 суток", "5 суток"])
        ax.set_ylabel("Ошибка, см")
        ax.margins(y=0.25)
    axs[0, 0].legend(frameon=False)
    save(fig, "water-02-errors-by-horizon.png")

    fig, axs = plt.subplots(2, 2, layout="constrained", figsize=(12, 6.4))
    fig.suptitle("Сравнение моделей на одинаковых датах", fontsize=16)
    models = [("live_model", "Рабочая модель", sea),
              ("persistence", "Последнее значение", ink), ("fixed_half_trend", "Локальный тренд w = 0,5", amber)]
    for profile, ax in zip(profiles, axs.flat):
        for index, (field, label, colour) in enumerate(models):
            ax.bar([h + (index - 1) * 0.30 for h in HORIZONS],
                   [metrics[profile.key][h]["estimators"][field]["mae_cm"] for h in HORIZONS],
                   width=0.28, color=colour, label=label)
        ax.set_title(profile.label)
        ax.set_xticks(HORIZONS, ["1 сутки", "3 суток", "5 суток"])
        ax.set_ylabel("MAE, см")
    handles, labels = axs[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="outside lower center", ncols=3)
    save(fig, "water-03-model-comparison.png")

    fig, ax = plt.subplots(layout="constrained", figsize=(10, 4.8))
    fig.suptitle("Глубина и пороги судов на участке № 1399", fontsize=16)
    ax.set_title("Один выпуск на срезе 22.09.2026 00:00 UTC · последующие промеры из РЕЧ-22")
    x = [date.fromisoformat(r["target"]) for r in control["days"]]
    ax.plot(x, [r["model_cm"] for r in control["days"]], color=sea, linestyle="--", marker="o", label="Прогноз глубины")
    ax.plot(x, [r["lower_cm"] for r in control["days"]], color=amber, marker="v", label="Осторожная оценка")
    ax.plot(x, [r["actual_cm"] for r in control["days"]], color=ink, marker="s", label="Измерено позже")
    for route, label, colour in (("yana-main", "Основное судно", "#a33949"),
                                  ("yana-shallow", "Ускоренный рейс", "#747580")):
        required = control["thresholds_cm"][route]
        ax.axhline(required, color=colour, linewidth=1.5, linestyle=":", label=f"{label} · {required:g} см")
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d.%m"))
    ax.set_xlabel("Местная дата цели")
    ax.set_ylabel("Глубина, см")
    ax.legend(frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.16), ncols=3)
    save(fig, "water-04-depth-vs-draft.png")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_EVIDENCE)
    parser.add_argument("--no-plots", action="store_true", help="write JSON and CSV without matplotlib")
    parser.add_argument("--quality-output", type=Path, help="write the compact operating water-quality report")
    parser.add_argument("--threshold-output", type=Path, help="write the point-depth threshold comparison")
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    yana, profiles = load_series()
    pairs, inventory = [], []
    for profile in profiles:
        scored, summary = audit_series(profile)
        pairs.extend(scored)
        inventory.append(summary)
    control = control_profile(yana, next(p for p in profiles if p.key == "yana-depth"))
    metrics = {}
    for series, rows in groupby(sorted(pairs, key=lambda p: (p.series, p.lead_days)), key=lambda p: p.series):
        metrics[series] = {h: summarize(list(samples), control["thresholds_cm"].values())
                           for h, samples in groupby(rows, key=lambda p: p.lead_days)}
    report = {
        "inputs_sha256": {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest()
                          for path in (YANA, INDIGIRKA, OUTCOMES)},
        "forecast_code_sha256": {
            name: sha256((ROOT / "packages/forecast" / name).read_bytes()).hexdigest()
            for name in ("river.py", "stations.py")
        },
        "series": inventory, "metrics": metrics, "control_profile": control,
    }
    (args.output / "water-metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (args.output / "water-walk-forward.csv").open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=Pair.__dataclass_fields__)
        writer.writeheader()
        writer.writerows(asdict(pair) for pair in pairs)
    if not args.no_plots:
        figures(args.output, profiles, pairs, metrics, control)
    if args.quality_output:
        quality = published_quality(profiles, pairs, report)
        args.quality_output.write_text(quality.model_dump_json(indent=2) + "\n", encoding="utf-8")
    if args.threshold_output:
        threshold_report = depth_threshold_report(yana, pairs, inventory)
        args.threshold_output.write_text(
            json.dumps(threshold_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
        )
    print(f"{len(profiles)} рядов · {len(pairs)} пар прогноза и факта · {sum(row['forecast_cutoffs_checked'] for row in inventory)} проверенных срезов")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Build the Yana exercise from the ArcticFlow archive's public CSV extracts.

Shipment, warehouse placement, vessel profiles, under-keel margins, bookings,
windows, rates and deadline are exercise assumptions. Hydrography, published
facts and historical outcomes retain their source links. No original PDFs are
copied into the repo.
"""

import argparse
import csv
import json
from datetime import UTC, date, datetime, time, timedelta, timezone
from pathlib import Path

SCENARIO = "yana-food-v2"
ORIGIN = "severny"
POINT = "ust-kuyga"
CARGO = "food"
LOT = "yana-food-lot-v1"
MASS_KG = 8000
LOCAL_OFFSET_H = 10
LOCAL = timezone(timedelta(hours=LOCAL_OFFSET_H))
DAY = timedelta(days=1)
LAST_READING = date(2026, 9, 24)
DEADLINE = "2026-09-24T14:00:00Z"
WINDOW = {"start": "2026-09-22T14:00:00Z", "end": DEADLINE}
SOUNDING_SITE = "Куйгинский"


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def midnight(day, zone=UTC):
    return (
        datetime.combine(day, time.min, zone)
        .astimezone(UTC)
        .isoformat()
        .replace("+00:00", "Z")
    )


def local_period(start, end):
    return {"start": midnight(start, LOCAL), "end": midnight(end + DAY, LOCAL)}


def evidence(kind, segment, measure, unit, value, issued, start, end, source, quality):
    return {
        "kind": kind,
        "segment": segment,
        "measure": measure,
        "unit": unit,
        "value": value,
        "issued_at": midnight(issued),
        "known_at": midnight(issued + DAY),
        "period": local_period(start, end),
        "source_ref": source,
        "quality": quality,
    }


def build_ice_context(path):
    report = json.loads(path.read_text(encoding="utf-8"))
    source = report["source"]
    return [
        {
            "kind": report["kind"],
            "segment": entry["segment"],
            "measure": report["measure"],
            "unit": report["unit"],
            "value": entry["value"],
            "issued_at": source["issued_at"],
            "known_at": source["known_at"],
            "period": entry["period"],
            "source_ref": source["url"],
            "quality": (
                f"Ориентировочный прогноз Якутского УГМС в публикации МЧС. "
                f"{source['availability_basis']} Участок рейса № 1399 за пределами "
                "подтверждённого охвата. Сведения показаны как контекст."
            ),
        }
        for entry in report["forecasts"]
    ]


def published_fact(scope, measure, value, as_at, known_at, source_ref, quality):
    return {
        "scope": scope,
        "measure": measure,
        "value_t": float(value),
        "as_at": midnight(as_at),
        "known_at": midnight(known_at),
        "source_ref": source_ref,
        "quality": quality,
    }


def build_published_facts(archive):
    plan_dir = archive / "02_plan"
    plan_source = next(
        row["url"]
        for row in rows(plan_dir / "sources.csv")
        if row["source_id"] == "PL_M7"
    )
    plan = {
        row["cargo_measure"]: row
        for row in rows(plan_dir / "tables" / "destination_demand_t.csv")
        if row["source_id"] == "PL_M7"
        and row["delivery_point"] == "Усть-Куйга"
        and row["district_served"] == "Усть-Янский"
    }
    facts = []
    plan_quality = (
        "Приложение № 7 к распоряжению № 326-р. Дата первичной веб-публикации неизвестна. "
        "Доступность условно принята с начала следующих суток UTC после даты распоряжения."
    )
    for cargo, label, quality in (
        (
            "Социально значимое продовольствие",
            "Социально значимое продовольствие",
            plan_quality,
        ),
        (
            "Мука в составе социально значимого продовольствия",
            "В том числе мука",
            "Мука входит в общий объём социально значимого продовольствия. "
            + plan_quality,
        ),
    ):
        item = plan[cargo]
        approved = date.fromisoformat(item["document_date"])
        facts.append(
            published_fact(
                "Усть-Куйга · утверждённая потребность по майской редакции",
                label,
                item["planned_t"],
                approved,
                approved + DAY,
                plan_source,
                quality,
            )
        )

    operations = archive / "04_operations"
    report_source = next(
        row["url"]
        for row in rows(operations / "sources.csv")
        if row["source_id"] == "OP01"
    )
    report = {
        row["metric"]: row
        for row in rows(operations / "delivery_snapshots.csv")
        if row["source_id"] == "OP01"
        and row["scope"] == "Яна"
        and row["observed_on"] == "2026-09-29"
        and row["unit"] == "t"
    }
    report_quality = (
        "Единица массы в публикации отсутствует. Масштаб «тыс. т» восстановлен по сопоставимым "
        "ведомственным сводкам. Здесь значения приведены в тоннах. Сводка опубликована 19.10, "
        "доступность принята с начала следующих суток UTC."
    )
    for metric in ("план", "отгружено", "доставлено"):
        item = report[metric]
        facts.append(
            published_fact(
                "Яна · все грузы отчёта Ленского бассейна",
                metric.capitalize(),
                item["value"],
                date.fromisoformat(item["observed_on"]),
                date.fromisoformat(item["published_on"]) + DAY,
                report_source,
                report_quality,
            )
        )
    return facts


def build_hydro(hydro_dir):
    reach = next(
        row
        for row in rows(hydro_dir / "waterways_2026.csv")
        if row["document_row"] == "1399"
    )
    river, gauge = reach["waterway"], reach["reference_gauge"]
    segment = (
        f"{river} · {reach['upstream']} — {reach['downstream']} "
        f"(№ {reach['document_row']}, {reach['length_km']} км)"
    )
    bulletins = {
        row["file"]: row["detail_url"]
        for row in rows(hydro_dir / "north_bulletins.csv")
    }
    levels = {
        row["date"]: row
        for row in rows(hydro_dir / "gauge_levels_2026.csv")
        if row["river"] == river
        and row["gauge"] == gauge
        and row["unit_datum"] == "cm_above_gauge_zero"
    }
    soundings = {
        row["date"]: row
        for row in rows(hydro_dir / "channel_soundings_2026.csv")
        if row["document_row"] == reach["document_row"]
    }
    readings = []
    for day in sorted(levels.keys() | soundings.keys()):
        if date.fromisoformat(day) > LAST_READING:
            break
        level, sounding = levels.get(day), soundings.get(day)
        publication = level or sounding
        if level and sounding and level["original_file"] != sounding["original_file"]:
            raise ValueError(f"Different bulletins for {day}")
        issued = datetime.fromisoformat(publication["published_local_as_listed"]).date()
        readings.append(
            {
                "day": day,
                "known_at": midnight(issued + DAY),
                "level_cm": float(level["level"]) if level else None,
                "depth_cm": float(sounding["depth_cm"])
                if sounding and exact_sounding(sounding)
                else None,
                "source_ref": bulletins[publication["original_file"]],
            }
        )

    official = next(
        row
        for row in rows(hydro_dir / "official_decadal_forecasts.csv")
        if row["document_row"] == reach["document_row"]
        and row["metric"] == "minimum_depth_cm"
        and row["forecast_from"] == "2026-09-21"
        and row["relation"] == "reported"
    )
    official_forecast = evidence(
        "forecast",
        segment,
        "Официальный прогноз минимальной глубины на декаду",
        "см",
        official["value"],
        datetime.fromisoformat(official["published_local_as_listed"]).date(),
        date.fromisoformat(official["forecast_from"]),
        date.fromisoformat(official["forecast_to"]),
        bulletins[official["file"]],
        "ФБУ «Администрация Ленского бассейна», РЕЧ-22. Покрытие 21–30 сентября по местным суткам. "
        "Доступность принята с начала следующих суток UTC.",
    )
    series = {
        "segment": segment,
        "gauge": gauge,
        "local_offset_h": LOCAL_OFFSET_H,
        "readings": readings,
    }
    return series, official_forecast, soundings, bulletins


def exact_sounding(row):
    return row["relation"] == "reported" and row["reported_site_text"] == SOUNDING_SITE


def make_path(segment, variant, label, start, end, mobilize_h, rate, exposure, draft):
    return {
        "id": f"yana-{variant}",
        "label": label,
        "mobilize_h": mobilize_h,
        "rate_rub_kg": rate,
        "exposure": exposure,
        "legs": [
            {
                "segment": segment,
                "origin": ORIGIN,
                "destination": POINT,
                "mode": "river",
                "operation": "sail",
                "start": start,
                "end": end,
                "resources": [f"yana-training-{variant}"],
                "window": WINDOW,
                "depth_m": None,
                "draft_m": draft,
                "margin_m": 0.1,
                "bans": [],
                "transfer_kg_h": None,
            }
        ],
    }


def resource(variant, capacity_kg, capacity_m3):
    return {
        "id": f"yana-training-{variant}",
        "carrier": "Учебный перевозчик",
        "node": ORIGIN,
        "available": {"start": "2026-09-22T00:00:00Z", "end": DEADLINE},
        "approach_to": ORIGIN,
        "approach_h": 0,
        "cargoes": [CARGO],
        "capacity_kg": capacity_kg,
        "capacity_m3": capacity_m3,
        "bookings": [],
    }


def shared_resource():
    return {
        **resource("shared", 10000, 18),
        "approach_h": 2,
        "cargoes": [CARGO, "municipal-equipment", "household-goods"],
        "bookings": [
            {
                "shipment_id": "yana-training-protected-shipment",
                "start": "2026-09-23T12:00:00Z",
                "end": "2026-09-24T00:00:00Z",
            }
        ],
    }


def build_contingency():
    source = "scripts/import_yana.py#build_contingency"
    late_cutoff = "2026-09-24T00:00:00Z"
    air_window = {"start": late_cutoff, "end": DEADLINE}
    road_window = {"start": "2026-12-15T00:00:00Z", "end": "2026-12-16T00:00:00Z"}
    assumptions = (
        "Учебная заявка на грузовой борт с наземной доставкой до получателя. "
        "Погодное окно, площадки, погрузка и совместимость сухого груза приняты условиями упражнения. "
        "Для выполнения нужно подтвердить полётное задание, погоду, площадки и перевозчика."
    )
    specs = [
        ("air-a-fast", "air", "Грузовой борт А · ранний вылет", "air-a", air_window,
         "2026-09-24T05:00:00Z", "2026-09-24T09:00:00Z", 3, 90, 30000, 1, assumptions),
        ("air-a-late", "air", "Грузовой борт А · поздний вылет", "air-a", air_window,
         "2026-09-24T08:00:00Z", "2026-09-24T12:00:00Z", 3, 70, 25000, 3, assumptions),
        ("air-b", "air", "Грузовой борт Б", "air-b", air_window,
         "2026-09-24T07:00:00Z", "2026-09-24T11:00:00Z", 3, 110, 50000, 2, assumptions),
        ("winter-road", "road", "Доставка по зимнику", "winter-truck", road_window,
         "2026-12-15T01:00:00Z", "2026-12-15T06:00:00Z", 24, 19, 15000, 3,
         ("Первый учебный выезд задан 15 декабря, после срока поставки 24 сентября. "
          "Открытие реального зимника, допустимая масса и допуск перевозчика требуют отдельного подтверждения.")),
    ]
    paths = []
    metadata = []
    for variant, mode, label, vehicle, window, start, end, mobilize, rate, fixed, exposure, limits in specs:
        path_id = f"yana-{variant}"
        paths.append({
            "id": path_id,
            "label": label,
            "mobilize_h": mobilize,
            "rate_rub_kg": rate,
            "exposure": exposure,
            "legs": [{
                "segment": "Северный — Усть-Куйга · учебный коридор",
                "origin": ORIGIN,
                "destination": POINT,
                "mode": mode,
                "operation": "transport",
                "start": start,
                "end": end,
                "resources": [f"yana-training-{vehicle}"],
                "window": window,
                "depth_m": None,
                "draft_m": None,
                "margin_m": 0,
                "bans": [],
                "transfer_kg_h": None,
            }],
        })
        metadata.append({
            "path_id": path_id,
            "known_at": late_cutoff,
            "source_ref": source,
            "assumptions": limits,
            "fixed_cost_rub": fixed,
        })
    fleet = [
        {**resource("air-a", 3000, 5), "available": air_window},
        {
            **resource("air-b", 3500, 6),
            "available": air_window,
            "approach_h": 1,
            "bookings": [{"shipment_id": "yana-training-air-booked",
                          "start": "2026-09-24T11:00:00Z", "end": DEADLINE}],
        },
        {**resource("winter-truck", 9000, 20), "available": road_window},
    ]
    case = {
        "known_at": "2026-09-22T00:00:00Z",
        "source_ref": source,
        "exposure_basis": (
            "Учебная экспозиция равна сумме погруженных килограммов, умноженных на балл рейса. "
            "Баллы 1, 2 и 3 задают рост уязвимости к выходу из окна и срыву приёмки. "
            "Шкала задаёт порядок сравнения, вероятности срыва в ней не оцениваются."
        ),
        "shortfall_rub_kg": 300,
        "shortfall_scenarios_rub_kg": [75, 100, 300],
        "emergency": metadata,
    }
    return paths, fleet, case


def build_bundle(series, reports, published_facts):
    segment = series["segment"]
    known_at = "2026-09-21T00:00:00Z"
    main = make_path(
        segment,
        "main",
        "Учебное основное судно",
        "2026-09-23T19:00:00Z",
        "2026-09-24T11:00:00Z",
        0,
        9,
        3,
        1.65,
    )
    shallow = make_path(
        segment,
        "shallow",
        "Учебное мелкосидящее судно · ускоренный рейс",
        "2026-09-23T00:00:00Z",
        "2026-09-23T12:00:00Z",
        18,
        14,
        1,
        1.1,
    )
    reserve = make_path(
        segment,
        "reserve",
        "Учебное резервное судно · малый трюм",
        "2026-09-23T16:00:00Z",
        "2026-09-24T06:00:00Z",
        8,
        11,
        2,
        0.95,
    )
    contingency_paths, emergency_fleet, contingency = build_contingency()
    return {
        "id": SCENARIO,
        "origin_class": "synthetic",
        "known_at": known_at,
        "points": {POINT: "Усть-Куйга"},
        "cargos": {CARGO: "Продовольствие"},
        "complete_pairs": [[POINT, CARGO]],
        "plans": [
            {
                "version": "yana-training-september",
                "point": POINT,
                "cargo": CARGO,
                "known_at": known_at,
                "season_kg": MASS_KG,
                "schedule": {DEADLINE: MASS_KG},
            }
        ],
        "receipts": [
            {
                "node": ORIGIN,
                "act_id": "yana-training-warehouse-receipt",
                "lot": LOT,
                "point": POINT,
                "cargo": CARGO,
                "kind": "transfer",
                "kg": MASS_KG,
                "occurred_at": known_at,
                "known_at": known_at,
            }
        ],
        "shipment": {
            "id": "yana-food-shipment-v1",
            "lot": LOT,
            "point": POINT,
            "origin": ORIGIN,
            "cargo": CARGO,
            "priority": 1,
            "mass_kg": MASS_KG,
            "volume_m3": 16,
            "deadline": DEADLINE,
            "reserve_kg": 0,
            "reroute_unshipped": True,
            "baseline": main,
            "alternatives": [shallow, reserve],
            "contingency_paths": contingency_paths,
        },
        "resources": [
            resource("main", 12000, 25),
            resource("shallow", 8000, 18),
            resource("reserve", 5000, 8),
            shared_resource(),
            *emergency_fleet,
        ],
        "contingency": contingency,
        "evidence": reports,
        "hydro": [series],
        "published_facts": published_facts,
    }


def build_outcomes(archive, segment, soundings, bulletins):
    outcomes = []
    for offset in range(7):
        measured = date(2026, 9, 22) + offset * DAY
        sounding = soundings.get(measured.isoformat())
        if not sounding or not exact_sounding(sounding):
            continue
        issued = datetime.fromisoformat(sounding["published_local_as_listed"]).date()
        outcomes.append(
            evidence(
                "historical_outcome",
                segment,
                "Суточный промер глубины",
                "см",
                sounding["depth_cm"],
                issued,
                measured,
                measured,
                bulletins[sounding["original_file"]],
                f"Куйгинский перекат, РЕЧ-22. Ширина по бюллетеню {sounding['width_m']} м. "
                "Пара относится к месту промера. Доступность принята с начала следующих суток UTC.",
            )
        )

    operations = archive / "04_operations"
    restriction = next(
        row
        for row in rows(operations / "operations_events.csv")
        if row["source_id"] == "OP21" and row["location"] == "Усть-Куйга – Северный"
    )
    order = next(
        row
        for row in rows(operations / "sources.csv")
        if row["source_id"] == restriction["source_id"]
    )
    outcomes.append(
        evidence(
            "historical_outcome",
            segment,
            "Ограничение осадки",
            "категория",
            "С 25 по 30 сентября действовало ограничение. Численный предел осадки неизвестен.",
            date(2026, 10, 2),
            date.fromisoformat(restriction["event_start"]),
            date.fromisoformat(restriction["event_end"]),
            order["url"],
            "Распоряжение Росморречфлота № АТ-308-р от 02.10. Точное время исходного извещения неизвестно. "
            "Для ретроспективы доступность условно принята с начала следующих суток UTC после даты федерального акта.",
        )
    )

    infrastructure = archive / "09_infrastructure"
    delivery = next(
        row
        for row in rows(infrastructure / "food_dispatch_records.csv")
        if row["destination_as_published"] == "Усть-Куйга"
        and row["reported_status"] == "reported_delivered"
    )
    source = next(
        row
        for row in rows(infrastructure / "sources.csv")
        if row["source_id"] == delivery["source_id"]
    )
    outcomes.append(
        evidence(
            "historical_outcome",
            delivery["destination_as_published"],
            "Овощи доставлены двумя рейсами из Якутска",
            "т",
            delivery["tonnes"],
            date.fromisoformat(delivery["reported_on"]),
            date.fromisoformat(delivery["start"]),
            date.fromisoformat(delivery["end"]),
            source["url"],
            "Совокупная масса двух реальных авиарейсов. Разбивка по рейсам неизвестна. "
            "Сводки расходятся по дате первого рейса (12 или 13 октября). У учебной партии отдельный учёт.",
        )
    )
    return outcomes


def main():
    data_dir = Path(__file__).resolve().parents[1] / "data"
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "archive",
        type=Path,
        help="directory containing 02_plan, 03_hydro, 04_operations and 09_infrastructure",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=data_dir / "synthetic",
    )
    args = parser.parse_args()
    series, official_forecast, soundings, bulletins = build_hydro(
        args.archive / "03_hydro"
    )
    reports = [
        official_forecast,
        *build_ice_context(data_dir / "processed" / "yana_ice.json"),
    ]
    artifacts = {
        f"{SCENARIO}.json": build_bundle(
            series, reports, build_published_facts(args.archive)
        ),
        f"{SCENARIO}.outcomes.json": build_outcomes(
            args.archive, series["segment"], soundings, bulletins
        ),
    }
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in artifacts.items():
        (args.output_dir / name).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()

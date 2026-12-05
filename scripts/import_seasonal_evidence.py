"""Rebuild the compact seasonal evidence edition from a verified local source bundle."""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
import json

from import_gefs import checksum, iso, write_json

SCHEMA = "seasonal-evidence-v1"
DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / "data/processed" / f"{SCHEMA}.json"
ROAD_SITE = "https://xn--80afcrbamb4aave1a.xn--p1ai/press-center/"
SCHEDULE_URL = ROAD_SITE + (
    "primernyj-grafik-otkrytiya-i-zakrytiya-sezonnykh-avtomobilnykh-dorog-"
    "v-zimnij-period-vremeni-2026-2027-godov"
)
SUMMARY_URL = ROAD_SITE + "ofitsialnaya-svodka-po-otkrytym-avtozimnikam-na-12-00-4-dekabrya-2026-goda"
ROAD_YANA = "Усть-Куйга — Казачье — Кресты — Усть-Янск"
ROAD_CLOSURE = "Усть-Куйга — Депутатский — Белая Гора"
ROAD_RIGHTS = (
    "Открытая лицензия не указана. Издатель требует атрибуцию. "
    "В производной сохранены фактические поля и ссылки."
)
ICE_RIGHTS = (
    "Открытая лицензия не подтверждена. В производной сохранены фактические поля "
    "с атрибуцией ГУ МЧС России по Республике Саха (Якутия)."
)
AVAILABILITY_BASIS = (
    "Часовой пояс публикации не подтверждён. Историческая доступность принята с 00:00 UTC "
    "следующих суток. Фактическое время первого получения неизвестно."
)


class Bundle:
    def __init__(self, directory: Path):
        self.directory = directory
        self.digests = {
            name: f"sha256:{digest}"
            for digest, name in (
                line.split(maxsplit=1) for line in (directory / "SHA256SUMS.txt").read_text().splitlines()
            )
        }

    def text(self, path: str) -> str:
        data = (self.directory / path).read_bytes()
        if checksum(data) != self.digests[path]:
            raise ValueError(f"SHA-256 differs for {path}")
        return data.decode("utf-8-sig")

    def json(self, path: str):
        return json.loads(self.text(path))

    def rows(self, path: str):
        return list(csv.DictReader(self.text(path).splitlines(keepends=True)))

    def artifact(self, path: str, kind: str, metadata: dict) -> dict:
        data = (self.directory / path).read_bytes()
        digest = checksum(data)
        if digest != self.digests[path] or digest != f"sha256:{metadata['sha256']}":
            raise ValueError(f"SHA-256 differs for {path}")
        if len(data) != metadata["bytes"]:
            raise ValueError(f"File size differs for {path}")
        return {
            "path": path,
            "kind": kind,
            "sha256": digest,
            "retrieved_at": metadata.get("retrieved_at_utc") or metadata.get("original_retrieval_date"),
            "created_at": metadata.get("created_at_utc"),
        }


def midnight(day: date, offset: int = 0) -> str:
    local = datetime.combine(day, time.min, timezone(timedelta(hours=offset)))
    return iso(local.astimezone(timezone.utc))


def validity(start: str, end: str | None, offset: int) -> dict:
    return {
        "start": midnight(date.fromisoformat(start), offset),
        "end": midnight(date.fromisoformat(end) + timedelta(days=1), offset) if end else None,
    }


def evidence(
    *, record_id: str, release_id: str, document_date: str, source_url: str, publication: str,
    basin: str, kind: str, section_id: str, segment: str, period: dict, measure: str, value,
    unit: str, restriction: str, authority: str, artifacts: list[dict], coverage: dict, **extra,
) -> dict:
    published = date.fromisoformat(publication[:10])
    primary = artifacts[0]
    return {
        "record_id": record_id,
        "release_id": release_id,
        "document_date": document_date,
        "source_url": source_url,
        "publication_as_listed": publication,
        "availability_basis": AVAILABILITY_BASIS,
        "issued_at": midnight(published),
        "known_at": midnight(published + timedelta(days=1)),
        "sha256": primary["sha256"],
        "artifact_kind": primary["kind"],
        "retrieved_at": primary["retrieved_at"],
        "artifacts": artifacts,
        "license": ICE_RIGHTS if authority == "official_forecast" else ROAD_RIGHTS,
        "basin": basin,
        "kind": kind,
        "authority": authority,
        "section_id": section_id,
        "segment": segment,
        "validity": period,
        "validity_end_known": period["end"] is not None,
        "measure": measure,
        "value": value,
        "unit": unit,
        "restriction": restriction,
        "coverage": coverage,
        **extra,
    }


def road_scope(road_name: str, **fields) -> dict:
    return {"scope": "road_section", "road_name": road_name, **fields}


def road_orders(bundle: Bundle, events: dict[str, dict], existing: dict[str, dict]):
    add = "winter/additions/"
    known = "winter/existing/"
    pdf_10t = bundle.json(add + "winter_2026_11_27_10t.metadata.json")
    html_10t = bundle.json(add + "winter_2026_11_30_10t_source.metadata.json")
    for key, filename, metadata, number in (
        ("WR10", "winter_2026_11_27_10t.pdf", pdf_10t, "04/1230"),
        ("WR20", "winter_2026_12_04_20t.pdf", existing["winter_2026_12_04_20t.pdf"], "04/1259"),
        ("WRCLOSE", "winter_2026_12_03_closure.pdf", existing["winter_2026_12_03_closure.pdf"], "04/1254"),
    ):
        source = events[key]
        is_closure = key == "WRCLOSE"
        is_first = key == "WR10"
        path = (add if is_first else known) + filename
        artifacts = [bundle.artifact(path, "original_signed_pdf", metadata)]
        if is_first:
            artifacts.append(bundle.artifact(
                add + "winter_2026_11_30_10t_source.html", "original_html", html_10t
            ))
            if int(source["gross_mass_limit_t"]) != metadata["constraint_value"]:
                raise ValueError("Mass limit differs for order 04/1230")
        target_date = source["effective_or_expected_date_start"]
        if is_closure:
            coverage = road_scope(
                ROAD_CLOSURE,
                boundaries_conflict=True,
                boundaries=[
                    {"source": "signed_order_pdf", "start_m": 223180, "end_m": 272180},
                    {"source": "official_news", "start_m": 223342, "end_m": 273000},
                ],
            )
            limitation = (
                "Движение запрещено из-за наледей. PDF указывает 223+180–272+180, "
                "официальная новость — 223+342–273+000. Точные границы расходятся. "
                "Документа о повторном открытии нет."
            )
        else:
            coverage = road_scope(
                ROAD_YANA, boundaries=[{"source": "signed_order_pdf", "start_m": 0, "end_m": 94000}],
                minimum_vehicle_spacing_m=70,
                standard_ref="ГОСТ Р 58948-2020",
                axle_evidence="Числовой предел осевой нагрузки и фактические нагрузки на оси автомобиля в приказе отсутствуют.",
            )
            limitation = (
                "Лимит полной массы автомобиля с грузом. Минимальная дистанция 70 м. "
                "Числовой предел осевой нагрузки в приказе не указан."
            )
        row = evidence(
            record_id=key, release_id=f"Дороги Арктики · приказ № {number}",
            document_date=target_date, source_url=source["source_url"],
            document_url=metadata.get("download_url") or metadata["source_url"],
            publication=source["published_display"].replace(" ", "T"), basin="yana", kind="observation",
            section_id="deputatsky-uyandi" if is_closure else "ust-kuiga-kazachye-km-0-94",
            segment=source["scope"], period=validity(target_date, None, 10),
            measure="road_closure" if is_closure else "road_gross_mass_limit_kg",
            value=None if is_closure else int(source["gross_mass_limit_t"]) * 1000,
            unit="статус" if is_closure else "кг", restriction=limitation, authority="binding_order",
            artifacts=artifacts, coverage=coverage, state="closed" if is_closure else "open",
        )
        verify_availability(source, row)
        yield row


def verify_availability(source: dict, row: dict):
    if source["available_at_utc_convention"] != row["known_at"]:
        raise ValueError(f"Historical availability differs for {row['record_id']}")


# Source rows are exact road plus section descriptions, so coincident endpoints
# in the indicative schedule cannot confer a permit for the signed-order road.
SUMMARY_SECTIONS = {
    (ROAD_YANA, "Участок п. Усть-Куйга — с. Казачье"): ("ust-kuiga-kazachye-km-0-94", "Усть-Куйга — Казачье", "yana"),
    (ROAD_YANA, "Участок с. Казачье — м. Кресты"): ("kazachye-kresty", "Казачье — Кресты", "yana"),
    (ROAD_YANA, "Участок м. Кресты — с. Усть-Янск"): ("kresty-ust-yansk", "Кресты — Усть-Янск", "yana"),
    (ROAD_CLOSURE, "Участок п. Депутатский — с. Уянди"): ("deputatsky-uyandi", "Депутатский — Уянди", "yana"),
    ("Индигир", "Участок м. Кумах-Сысы — с. Соболох"): ("kumakh-sysy-sobolokh", "Кумах-Сысы — Соболох", "indigirka"),
    ("Индигир", "Участок с. Хонуу — с. Кулун-Елбут"): ("khonuu-kulun-elbut", "Хонуу — Кулун-Елбут", "indigirka"),
    ("Индигир", "Подъезд к с. Буор-Сысы"): ("buor-sysy-access", "Подъезд к Буор-Сысы", "indigirka"),
}


def road_summaries(bundle: Bundle, existing: dict[str, dict]):
    filename = "winter_actual_2026_12_04.csv"
    path = "winter/existing/" + filename
    artifact = bundle.artifact(path, "derived_csv", existing[filename])
    found = set()
    for source in bundle.rows(path):
        road = source["road_name"].replace(" – ", " — ")
        section = source["section_description"].replace(" – ", " — ")
        key = (road, section)
        if key not in SUMMARY_SECTIONS:
            continue
        found.add(key)
        section_id, label, basin = SUMMARY_SECTIONS[key]
        state = {"open": "open", "temporarily_restricted": "ambiguous"}[source["category_in_bulletin"]]
        limitation = (
            "Сводка указывает временное ограничение до 10 т. Основание для отмены закрытия не указано."
            if state == "ambiguous" else
            "Статус этого участка по сводке на 12:00. Свидетельство относится к указанному плечу."
        )
        source_date = source["observed_on"]
        yield evidence(
            record_id=f"OP33-{section_id}", release_id="Дороги Арктики · сводка на 12:00",
            document_date=source_date, source_url=SUMMARY_URL, publication=source_date + "T12:03",
            basin=basin, kind="observation", section_id=section_id, segment=label,
            period=validity(source_date, None, 11 if basin == "indigirka" else 10),
            measure="road_gross_mass_limit_kg", value=int(source["vehicle_total_mass_t_as_printed"]) * 1000,
            unit="кг", restriction=limitation, authority="status_summary", artifacts=[artifact],
            coverage=road_scope(road, reference_as_listed=source_date + "T" + source["bulletin_local_time"]),
            state=state,
        )
    if found != SUMMARY_SECTIONS.keys():
        raise ValueError("A required road section is missing from the status summary")


SCHEDULE_SECTIONS = {
    "22": ("98 ОП РЗ 98К-007", "yana-ust-kuiga-kazachye", "Усть-Куйга — Казачье", "yana"),
    "54": ("98 ОП МЗ 98Н-008", "kresty-ust-kuiga-kazachye-planned", "Усть-Куйга — Казачье", "yana"),
    "31": ("98 ОП РЗ 98К-008", "belaya-gora-allaikhovsky-border", "Белая Гора — граница Аллаиховского района", "indigirka"),
    "32": ("98 ОП РЗ 98К-008", "allaikhovsky-border-olenegorsk", "Граница Аллаиховского района — Оленегорск", "indigirka"),
    "33": ("98 ОП РЗ 98К-008", "olenegorsk-chokurdakh", "Оленегорск — Чокурдах", "indigirka"),
}


def road_schedule(bundle: Bundle, existing: dict[str, dict]):
    prefix = "winter/existing/"
    filename = "winter_road_schedule.csv"
    artifacts = [
        bundle.artifact(prefix + filename, "derived_csv", existing[filename]),
        bundle.artifact(prefix + "arctic_roads_2026_2027.pdf", "original_signed_pdf", existing["arctic_roads_2026_2027.pdf"]),
        bundle.artifact(prefix + "arctic_roads_2026_2027.xls", "original_xls", existing["arctic_roads_2026_2027.xls"]),
    ]
    rows = {row["row_id"]: row for row in bundle.rows(prefix + filename)}
    for row_id, (road_code, section_id, label, basin) in SCHEDULE_SECTIONS.items():
        source = rows[row_id]
        if source["road_code"] != road_code:
            raise ValueError(f"Road code differs in schedule row {row_id}")
        opens = {
            f"{tonnes * 1000}": source[f"planned_open_{tonnes}t"]
            for tonnes in (10, 20, 30)
            if source[f"planned_open_{tonnes}t"]
        }
        published = source["page_date"]
        closure = source["planned_close"]
        yield evidence(
            record_id=f"OP10-{row_id}", release_id="Дороги Арктики · график 2026/27",
            document_date=published, source_url=SCHEDULE_URL, publication=published,
            document_url=existing["arctic_roads_2026_2027.pdf"]["source_url"],
            basin=basin, kind="forecast", section_id=section_id, segment=label,
            period=validity(min(opens.values()), closure, 11 if basin == "indigirka" else 10),
            measure="road_schedule", value=closure, unit="ориентир закрытия",
            restriction="Примерный график. Для проезда требуется подтверждённое открытие каждого плеча.",
            authority="indicative_schedule", artifacts=artifacts,
            coverage=road_scope(
                source["road_name"], road_id=road_code, planned_open_by_gross_mass_kg=opens,
                planned_close=closure, from_name=source["from_name"], to_name=source["to_name"],
            ),
            state="planned",
        )


ICE_SECTIONS = {
    "ICE5831339": ("5831339", "indigirka", "belaya-gora-chokurdakh", "stable_ice_onset", "river_reach"),
    "ICE5764236Y": ("5764236", "yana", "yana-yubileynoye", "spring_breakup", "station"),
    "ICE5764236I": ("5764236", "indigirka", "indigirka-belaya-gora-station", "spring_breakup", "station"),
    "ICE5765445": ("5765445", "yana", "yana-yubileynoye", "spring_breakup", "station"),
}


def ice_forecasts(bundle: Bundle, events: dict[str, dict]):
    manifest = {row["path"]: row for row in bundle.json("ice/manifest.json")["files"]}
    for key, (number, basin, section_id, measure, scope) in ICE_SECTIONS.items():
        source = events[key]
        filename = f"mchs_{number}.extract.json"
        path = "ice/" + filename
        extract = bundle.json(path)
        location = extract["additional_forecast"] if key == "ICE5764236I" else extract
        start = location["expected_window_local_date_start"]
        end = location["expected_window_local_date_end_inclusive"]
        if (
            extract["source_url"] != source["source_url"]
            or start != source["effective_or_expected_date_start"]
            or end != source["expected_date_end_inclusive"]
            or extract["published_local_as_listed"] != source["published_display"].replace(" ", "T") + ":00"
        ):
            raise ValueError(f"Ice source tables disagree for {key}")
        published = extract["published_local_as_listed"]
        row = evidence(
            record_id=key, release_id=f"МЧС · № {number}", document_date=published[:10],
            source_url=extract["source_url"], publication=published, basin=basin, kind="forecast",
            section_id=section_id, segment=source["scope"], period=validity(start, end, 11 if basin == "indigirka" else 10),
            measure=measure, value=f"{date.fromisoformat(start):%d.%m}–{date.fromisoformat(end):%d.%m}",
            unit="интервал дат",
            restriction=(
                "Прогноз явления для участка. Допуск требует применимого правила судна."
                if scope == "river_reach" else
                "Прогноз вскрытия в точке. Срок окончания ледохода и очистка судового пути неизвестны."
            ),
            authority="official_forecast",
            artifacts=[bundle.artifact(path, "verified_structured_extract", manifest[filename])],
            coverage={
                "scope": scope, "expected_local_start": start, "expected_local_end_inclusive": end,
                "site_as_listed": location["geography"], "source_target_wording": extract["source_target_wording"],
                "html_http_status_in_bundle": extract["raw_download_http_status"],
            },
        )
        verify_availability(source, row)
        yield row


def build(directory: Path) -> dict:
    bundle = Bundle(directory)
    existing = {row["file"]: row for row in bundle.json("winter/existing/manifest.json")}
    events = {row["record_id"]: row for row in bundle.rows("source_events.csv")}
    records = [
        *road_orders(bundle, events, existing),
        *road_summaries(bundle, existing),
        *road_schedule(bundle, existing),
        *ice_forecasts(bundle, events),
    ]
    records.sort(key=lambda row: (row["known_at"], row["record_id"]))
    return {"schema": SCHEMA, "records": records}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="directory with SHA256SUMS.txt from the winter/ice review ZIP")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    write_json(args.output, build(args.bundle))


if __name__ == "__main__":
    main()

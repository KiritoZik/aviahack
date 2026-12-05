"""Rebuild public evidence records from the desktop archive and its additions."""

import argparse
import csv
from datetime import datetime, date, time, timedelta, timezone
from html import unescape
from pathlib import Path
import json
import re

from import_gefs import checksum, iso, request, write_json

REACH = {"1399": "Яна · Усть-Куйга — Северный (№ 1399, 126 км)", "1405": "Белая Гора — Чокурдах"}
MCHS = "https://14.mchs.gov.ru/deyatelnost/press-centr/operativnaya-informaciya/"
END_OF_SEASON = (
    "https://www.albvvp.ru/press-center/news/novosti-organizatsii/"
    "itogi-arkticheskoy-navigatsii-2026-goda-zakrytie-sudokhodnoy-obstanovki-na-rekakh-yana-i-indigirka/"
)
ICE = {
    "Сайды - Усть-Куйга": ("yana", "Сайды — Усть-Куйга", "01 – 04.10", 1, 4, 10),
    "Юбилейная": ("yana", "Юбилейная (гидропост)", "03 – 05.10", 3, 5, 10),
    "Усть-Мома - Белая Гора": ("indigirka", "Усть-Мома — Белая Гора", "04 – 08.10", 4, 8, 11),
    "Чокурдах": ("indigirka", "Чокурдах (гидропост)", "08 - 10.10", 8, 10, 11),
}
STABLE_ICE = {
    "Верхоянск -Батагай - Юбилейная": ("yana", "Верхоянск — Батагай — Юбилейная", "02 - 04 октября", 2, 4, 10),
    "Белая Гора - Чокурдах": ("indigirka", REACH["1405"], "05-09 октября", 5, 9, 11),
}
RIGHTS = (
    "Явная открытая лицензия на страницу не обнаружена. Исходная страница хранится локально. "
    "Производная содержит фактические поля с атрибуцией."
)
BY_DAY = "Публикация датирована на странице. Доступность принята с 00:00 UTC следующих суток."
UNCONFIRMED_ZONE = (
    "Время указано в источнике без часового пояса. "
    "Доступность принята с 00:00 UTC следующих суток."
)


def mchs_timestamp(raw: str) -> datetime:
    match = re.search(r'itemprop="datePublished"\s+datetime="([^"]+)"', raw)
    if not match:
        raise ValueError("MChS page is missing datePublished")
    return datetime.fromisoformat(match.group(1))


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def midnight(day, offset=0):
    return iso(datetime.combine(day, time.min, timezone(timedelta(hours=offset))).astimezone(timezone.utc))


def period(start, end_inclusive, offset):
    return {"start": midnight(start, offset), "end": midnight(end_inclusive + timedelta(days=1), offset)}


def download(archive_additions):
    sources = [
        ("mchs-20260920", MCHS + "5829357", date(2026, 9, 20), date(2026, 9, 21), date(2026, 10, 10)),
        ("mchs-20260921", MCHS + "prognozy/5829763", date(2026, 9, 21), date(2026, 9, 22), date(2026, 10, 10)),
        ("mchs-20260922", MCHS + "5830294", date(2026, 9, 22), date(2026, 9, 23), date(2026, 10, 10)),
        ("mchs-20260924", MCHS + "5831339", date(2026, 9, 24), date(2026, 10, 2), date(2026, 10, 9)),
        ("albvvp-20261019", END_OF_SEASON, date(2026, 10, 19), date(2026, 9, 25), date(2026, 9, 30)),
    ]
    manifest_path = archive_additions / "waterway-manifest.json"
    previous = {row["release_id"]: row for row in json.loads(manifest_path.read_text())} if manifest_path.exists() else {}
    manifest = []
    for release_id, url, published, start, end in sources:
        saved = previous.get(release_id)
        if saved and saved["source_url"] == url:
            content = (archive_additions / saved["path"]).read_bytes()
            if checksum(content) != saved["sha256"]:
                raise ValueError(f"Checksum differs for {saved['path']}")
            manifest.append(saved)
            continue
        content, headers, _ = request(url, headers={"User-Agent": "curl/8.14.1"})
        if "text/html" not in headers["Content-Type"]:
            raise ValueError(f"{url} did not return an HTML document")
        relative = Path("waterway") / (release_id + ".html")
        target = archive_additions / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        manifest.append({
            "path": str(relative),
            "source_url": url,
            "release_id": release_id,
            "issued_at": midnight(published),
            "document_date": published.isoformat(),
            "validity": period(start, end, 10),
            "known_at": midnight(published + timedelta(days=1)),
            "retrieved_at": iso(datetime.now(timezone.utc).replace(microsecond=0)),
            "availability_basis": BY_DAY,
            "license": RIGHTS,
            "sha256": checksum(content),
        })
    write_json(manifest_path, manifest)


def official_records(additions):
    manifest = json.loads((additions / "waterway-manifest.json").read_text())
    for source in manifest:
        raw = (additions / source["path"]).read_bytes()
        if checksum(raw) != source["sha256"]:
            raise ValueError(f"Checksum differs for {source['path']}")
        html = raw.decode("utf-8")
        document = " ".join(unescape(re.sub("<[^>]+>", " ", html)).split())
        for key in ("path", "retrieved_at"):
            del source[key]
        if source["release_id"].startswith("mchs"):
            publication = date.fromisoformat(source["document_date"])
            listed = mchs_timestamp(html)
            if listed.date() != publication or f"{publication.day} сентября 2026" not in document:
                raise ValueError(f"Publication date differs for {source['source_url']}")
            stable = "Прогноз начала устойчивого ледообразования" in document
            measure = "stable_ice_onset" if stable else "first_floating_ice"
            ice_reaches = STABLE_ICE if stable else ICE
            normalized = document.replace("–", "-").replace("—", "-")
            for label, (basin, reach, quoted, start, end, offset) in ice_reaches.items():
                if not re.search(re.escape(label) + r"\*? " + re.escape(quoted.replace("–", "-")), normalized):
                    raise ValueError(f"Ice row missing in {source['source_url']}: {label}")
                restriction = (
                    "Официальный прогноз для участка Белая Гора — Чокурдах. "
                    "Применимость к учебным плечам demo-* требует географической привязки."
                    if stable and basin == "indigirka"
                    else "Контекст соседнего участка или гидропоста. Для перехода нужен бюллетень по самому плечу."
                )
                yield {
                    **source,
                    "kind": "forecast",
                    "publication_as_listed": listed.isoformat(timespec="minutes"),
                    "availability_basis": UNCONFIRMED_ZONE,
                    "basin": basin,
                    "segment": reach,
                    "measure": measure,
                    "value": f"{start:02}–{end:02}.10",
                    "unit": "интервал дат",
                    "validity": period(date(2026, 10, start), date(2026, 10, end), offset),
                    "restriction": restriction,
                }
        else:
            if "Октябрь 19, 2026" not in document or document.count("введено ограничение по осадке судов") < 2:
                raise ValueError(f"Navigation outcome changed in {source['source_url']}")
            for basin, reach in zip(("yana", "indigirka"), REACH.values()):
                yield {
                    **source,
                    "kind": "historical_outcome",
                    "basin": basin,
                    "segment": reach,
                    "measure": "draft_restriction",
                    "value": None,
                    "unit": "см",
                    "restriction": "Октябрьская сводка. Численный предел осадки не указан.",
                }


def archive_records(archive):
    hydro = archive / "03_hydro"
    catalog = {row["path"]: row["sha256"] for row in rows(archive / "catalog" / "files.csv")}

    def checked_rows(name):
        path = hydro / name
        expected = catalog[str(path.relative_to(archive))]
        if checksum(path.read_bytes()) != f"sha256:{expected}":
            raise ValueError(f"Desktop archive changed: {path}")
        return rows(path)

    bulletins = {row["file"]: row for row in checked_rows("north_bulletins.csv")}
    verified = set()

    def source(name):
        bulletin = bulletins[name]
        relpath = "03_hydro/" + name
        expected = f"sha256:{catalog[relpath]}"
        if name not in verified:
            if checksum((archive / relpath).read_bytes()) != expected:
                raise ValueError(f"Desktop archive changed: {relpath}")
            verified.add(name)
        day = date.fromisoformat(bulletin["date"])
        return {
            "release_id": f"rech22-{day}",
            "source_url": bulletin["detail_url"],
            "document_url": bulletin["download_url"],
            "document_date": day.isoformat(),
            "issued_at": midnight(day),
            "known_at": midnight(day + timedelta(days=1)),
            "publication_as_listed": f"{day}T{bulletin['published_local_time_as_listed']}",
            "availability_basis": UNCONFIRMED_ZONE,
            "license": RIGHTS,
            "sha256": expected,
        }

    for row in checked_rows("channel_soundings_2026.csv"):
        day, reach = row["date"], row["document_row"]
        if not "2026-09-17" <= day <= "2026-09-25" or reach not in REACH or row["relation"] != "reported":
            continue
        day = date.fromisoformat(day)
        yield {
            **source(row["original_file"]),
            "kind": "observation",
            "basin": "yana" if reach == "1399" else "indigirka",
            "segment": REACH[reach],
            "measure": "measured_depth",
            "value": int(row["depth_cm"]),
            "unit": "см",
            "validity": period(day, day, 10 if reach == "1399" else 11),
            "restriction": (
                f"Промер одного сечения, {row['reported_site_text']}, строка № {reach}. "
                "Действительность на будущем переходе требует свежего подтверждения."
            ),
        }

    for row in checked_rows("official_decadal_forecasts.csv"):
        if row["forecast_from"] != "2026-09-21" or row["relation"] != "reported":
            continue
        start, end = date.fromisoformat(row["forecast_from"]), date.fromisoformat(row["forecast_to"])
        if row["metric"] == "minimum_depth_cm" and row["document_row"] in REACH:
            reach = row["document_row"]
            segment = REACH[reach]
            basin = "yana" if reach == "1399" else "indigirka"
            restriction = "Минимум по декаде. Для рейса нужен промер на подходящем участке и интервале."
        elif row["metric"] == "minimum_stage_cm" and row["gauge"] in ("Усть-Куйга", "Белая Гора"):
            segment = f"{row['gauge']} (гидропост)"
            basin = "yana" if row["gauge"] == "Усть-Куйга" else "indigirka"
            restriction = "Отсчёт от нуля гидропоста."
        else:
            continue
        yield {
            **source(row["file"]),
            "kind": "forecast",
            "basin": basin,
            "segment": segment,
            "measure": row["metric"],
            "value": int(row["value"]),
            "unit": "см",
            "validity": period(start, end, 10 if basin == "yana" else 11),
            "restriction": restriction,
        }

    for basin, reach in zip(("yana", "indigirka"), REACH.values()):
        yield {
            **source("originals/north_bulletins/2026-09-25.pdf"),
            "kind": "observation",
            "basin": basin,
            "segment": reach,
            "measure": "draft_restriction",
            "value": None,
            "unit": "см",
            "validity": period(date(2026, 9, 25), date(2026, 9, 25), 10 if basin == "yana" else 11),
            "validity_end_known": False,
            "restriction": (
                "Путевое извещение вводит регламентацию загрузки с 25 сентября. "
                "Численный предел осадки и дата окончания в выпуске отсутствуют."
            ),
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/processed/waterway-evidence-v1.json"))
    parser.add_argument("--outcomes-output", type=Path, default=Path("data/processed/waterway-outcomes-v1.json"))
    parser.add_argument("--fetch-official", action="store_true")
    args = parser.parse_args()
    additions = args.archive / "additions"
    if args.fetch_official:
        download(additions)
    evidence = list(archive_records(args.archive)) + list(official_records(additions))
    write_json(args.output, {
        "schema": "waterway-evidence-v1",
        "records": [row for row in evidence if row["kind"] != "historical_outcome"],
    })
    write_json(args.outcomes_output, {
        "schema": "waterway-outcomes-v1",
        "records": [row for row in evidence if row["kind"] == "historical_outcome"],
    })


if __name__ == "__main__":
    main()

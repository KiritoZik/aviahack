"""Rebuild the Chokurdakh bulletin comparison from the published archive, without network I/O."""
import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html import unescape
from io import StringIO
import json
from pathlib import Path
import re
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUTCOMES = ROOT / "data/synthetic/demo-indigirka-coal-v1.outcomes.json"
ARCHIVE_HASH = "25329c729828b9a5e4bf8d57f211927eff01b446943934f0f7c4712373e81e71"
STATION = "Чокурдах"
RIVER = "Индигирка"
DAY = "2026-10-09"
PREFIX = "ice_2026-12-05/"


def only(rows):
    row, = rows
    return row


def utc(value):
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def derive(archive):
    assert sha256(archive.read_bytes()).hexdigest() == ARCHIVE_HASH, "unexpected ZIP revision"
    with ZipFile(archive) as source:
        manifest = {r["path"]: r for r in csv.DictReader(StringIO(
            source.read(PREFIX + "manifest.csv").decode("utf-8-sig")))}

        def read(name):
            raw = source.read(PREFIX + name)
            assert sha256(raw).hexdigest() == manifest[name]["sha256"], name
            return raw.decode("utf-8-sig")

        def table(name):
            return csv.DictReader(StringIO(read("operational/derived/" + name)))

        f = only(r for r in table("mchs_ice_forecast_issues_2026.csv")
                 if r["source_id"] == "5829357" and r["river"] == RIVER and r["site_or_reach"] == STATION)
        extract = json.loads(read("operational/sources/mchs/mchs_5829357_forecast_extract.json"))
        row = only(r for r in extract["rows"] if r["river"] == RIVER and r["site_or_reach"] == STATION)
        assert all(row[k] == f[k] for k in ("window_start", "window_end_inclusive", "source_asterisk"))
        assert extract["table_event"] == f["event"] and extract["source_url"] == f["source_url"]
        assert extract["site_published_wall_time"] == f["published_wall_time"] and extract["timezone"] is None
        existing = json.loads((ROOT / "data/processed/waterway-evidence-v1.json").read_bytes())
        forecast = only(r for r in existing["records"] if r["source_url"] == f["source_url"]
                        and r["segment"] == STATION + " (гидропост)" and r["measure"] == "first_floating_ice")
        start = date.fromisoformat(f["window_start"])
        end = date.fromisoformat(f["window_end_inclusive"])
        local = timezone(timedelta(hours=11))
        assert forecast["validity"] == {
            "start": utc(datetime.combine(start, time.min, local)),
            "end": utc(datetime.combine(end + timedelta(days=1), time.min, local)),
        }
        next_day = datetime.fromisoformat(f["published_wall_time"]).date() + timedelta(days=1)
        assert forecast["known_at"] == utc(datetime.combine(next_day, time.min, timezone.utc))

        o = only(r for r in table("yakut_ugms_reported_ice_2026.csv") if r["bulletin_as_of_date"] == DAY
                 and r["river"] == RIVER and r["site_or_reach"] == STATION)
        assert o["observed_phenomenon"] == "плавучие формы льда" and o["status"] == "сообщение о появлении"
        original = "operational/" + o["original_file"]
        article = " ".join(unescape(re.sub(r"<[^>]+>", " ", read(original))).split())
        sentence = re.search(r"На р\.Индигирка у п\.Чокурдах [^.]+\.", article).group()
        assert "на 4 суток позже нормы отмечается появление плавучих форм льда" in sentence
        rss = "operational/sources/yakut_ugms/rss_202610_2.xml"
        item = only(i for i in ElementTree.fromstring(read(rss)).findall(".//item")
                    if i.findtext("link") == o["source_url"] == manifest[original]["source"])
        assert "9 октября 2026 года" in " ".join(item.findtext("title").split())
        published = parsedate_to_datetime(item.findtext("pubDate"))
        assert published == datetime.fromisoformat(o["published_at_utc"])
        return {
            "kind": "station_ice_case",
            "forecast": {
                "issue_id": f["source_id"], "river": RIVER, "station": STATION, "phenomenon": f["event"],
                "window_label": forecast["value"], "validity": forecast["validity"], "known_at": forecast["known_at"],
                "availability_basis": forecast["availability_basis"], "source_ref": f["source_url"],
            },
            "report": {
                "report_date": o["bulletin_as_of_date"], "occurred_at": None, "published_at": utc(published),
                "statement": sentence, "source_ref": o["source_url"], "rss_ref": manifest[rss]["source"],
            },
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--print-record", action="store_true", help="print the derived outcome as JSON")
    args = parser.parse_args()
    record = derive(args.archive)
    if args.print_record:
        print(json.dumps(record, ensure_ascii=False, indent=2))
    else:
        stored = only(r for r in json.loads(OUTCOMES.read_bytes()) if r["kind"] == record["kind"]
                      and r["forecast"]["issue_id"] == record["forecast"]["issue_id"])
        assert record == stored, "the archived inputs do not reproduce the stored case"
        print("Чокурдах · МЧС № 5829357 · оригинал обзора 09.10 и RSS совпали с сохранённой записью.")

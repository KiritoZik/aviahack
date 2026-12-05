"""Archive NOAA GEFS subsets and rebuild the offline operating weather input."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from hashlib import sha256
import json
from pathlib import Path
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

NOAA = "https://noaa-gefs-pds.s3.amazonaws.com"
LICENSE = "NOAA NODD open-use terms (attribution requested): https://registry.opendata.aws/noaa-gefs/"
MEMBERS = ("c00", "p01", "p02")
HORIZONS = (6, 24, 48, 72, 120)
FIELDS = (
    ("TMP", "2 m above ground"),
    ("UGRD", "10 m above ground"),
    ("VGRD", "10 m above ground"),
    ("APCP", "surface"),
)
# Closed boxes (south, north, west, east), sampled at GEFS 0.5° grid centres.
REGIONS = {"yana": (69.5, 71.0, 134.5, 137.0), "indigirka": (66.0, 71.0, 143.0, 149.0)}


def iso(value):
    return value.isoformat().replace("+00:00", "Z")


def releases():
    for day in range(16, 24):
        yield datetime(2026, 9, day, 18, tzinfo=timezone.utc)
    yield datetime(2026, 9, 22, tzinfo=timezone.utc)


def request(url, method="GET", headers=None):
    for attempt in range(4):
        try:
            with urlopen(Request(url, method=method, headers=headers or {}), timeout=30) as response:
                return response.read(), response.headers, response.status
        except (URLError, TimeoutError):
            if attempt == 3:
                raise
            time.sleep(2**attempt)


def checksum(data):
    return "sha256:" + sha256(data).hexdigest()


def source_fields(url, headers, issue, end):
    return {
        "source_url": url,
        "release_id": f"gefs-{issue:%Y%m%d%H}",
        "issued_at": iso(issue),
        "valid_to": iso(end),
        "retrieved_at": iso(datetime.now(timezone.utc).replace(microsecond=0)),
        "known_at": iso(parsedate_to_datetime(headers["Last-Modified"])),
        "availability_basis": "HTTP Last-Modified of this NOAA S3 object revision",
        "etag": headers["ETag"],
        "license": LICENSE,
    }


def archive_object(root, issue, member, horizon):
    cycle = f"{issue:%H}"
    name = f"ge{member}.t{cycle}z.pgrb2a.0p50.f{horizon:03d}"
    prefix = f"gefs.{issue:%Y%m%d}/{cycle}/atmos/pgrb2ap5"
    url = f"{NOAA}/{prefix}/{name}"
    index, index_headers, _ = request(url + ".idx")
    _, object_headers, _ = request(url, method="HEAD")
    length = int(object_headers["Content-Length"])
    lines = [line.split(":") for line in index.decode("ascii").splitlines()]
    offsets = [int(line[1]) for line in lines] + [length]
    records = [
        (offsets[pos], offsets[pos + 1])
        for pos, line in enumerate(lines)
        if tuple(line[3:5]) in FIELDS
    ]
    if len(records) != len(FIELDS):
        raise ValueError(f"{url} has {len(records)} of {len(FIELDS)} requested fields")
    first, last = records[0][0], records[-1][1]
    expected_range = f"bytes {first}-{last - 1}/{length}"
    data, headers, status = request(
        url, headers={"Range": f"bytes={first}-{last - 1}", "If-Match": object_headers["ETag"]}
    )
    if status != 206 or headers["Content-Range"] != expected_range or len(data) != last - first:
        raise ValueError(f"{url} did not return {expected_range}")
    subset = b"".join(data[start - first : end - first] for start, end in records)
    target = root / "noaa-gefs" / f"{issue:%Y%m%d%H}"
    target.mkdir(parents=True, exist_ok=True)
    index_path = target / (name + ".idx")
    grib_path = target / (name + ".subset.grib2")
    index_path.write_bytes(index)
    grib_path.write_bytes(subset)
    end = issue + timedelta(hours=horizon)
    start = end - timedelta(hours=6)  # APCP fields in this selection accumulate for six hours.
    return {
        "member": member,
        "lead_hours": horizon,
        "valid_from": iso(start),
        "index": {
            **source_fields(url + ".idx", index_headers, issue, end),
            "path": str(index_path.relative_to(root)),
            "sha256": checksum(index),
        },
        "grib": {
            **source_fields(url, headers, issue, end),
            "path": str(grib_path.relative_to(root)),
            "byte_ranges": records,
            "sha256": checksum(subset),
        },
    }


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    tmp.replace(path)


def fetch(root):
    jobs = [(issue, member, horizon) for issue in releases() for member in MEMBERS for horizon in HORIZONS]
    with ThreadPoolExecutor(max_workers=16) as pool:
        futures = [pool.submit(archive_object, root, *job) for job in jobs]
        objects = [future.result() for future in futures]
    write_json(root / "gefs-manifest.json", objects)


def read_checked(root, row):
    path = root / row["path"]
    data = path.read_bytes()
    if checksum(data) != row["sha256"]:
        raise ValueError(f"Checksum differs for {path}")
    return data


def aggregate(path, valid_to):
    from eccodes import codes_get, codes_get_array, codes_grib_new_from_file, codes_release
    import numpy as np

    fields = {}
    with path.open("rb") as stream:
        while field := codes_grib_new_from_file(stream):
            try:
                valid = datetime.strptime(
                    f"{codes_get(field, 'validityDate')}{codes_get(field, 'validityTime'):04}",
                    "%Y%m%d%H%M",
                ).replace(tzinfo=timezone.utc)
                if iso(valid) != valid_to:
                    raise ValueError(f"Validity mismatch in {path}")
                if codes_get(field, "shortName") in ("tp", "apcp") and (
                    codes_get(field, "endStep") - codes_get(field, "startStep") != 6
                ):
                    raise ValueError(f"Unexpected precipitation window in {path}")
                values = codes_get_array(field, "values")
                short_name = codes_get(field, "shortName")
                if short_name in ("tp", "apcp"):
                    unit = codes_get(field, "units")
                    if unit in ("m", "m of water equivalent"):
                        values = values * 1000
                    elif unit != "kg m**-2":
                        raise ValueError(f"Unexpected precipitation units {unit} in {path}")
                    short_name = "apcp"
                fields[short_name] = values
                lat = codes_get_array(field, "latitudes")
                lon = codes_get_array(field, "longitudes")
            finally:
                codes_release(field)
    temp = fields["2t"] - 273.15
    rain = fields["apcp"]
    wind = np.hypot(fields["10u"], fields["10v"])
    result = {}
    for region, (south, north, west, east) in REGIONS.items():
        box = (south <= lat) & (lat <= north) & (west <= lon) & (lon <= east)
        sampled = np.stack((temp[box], rain[box], wind[box]))
        if not sampled.size or not np.isfinite(sampled).all():
            raise ValueError(f"Missing values for {region} in {path}")
        result[region] = {
            "grid_cells": int(box.sum()),
            "air_temp_min_c": round(float(temp[box].min()), 3),
            "air_temp_max_c": round(float(temp[box].max()), 3),
            "precip_6h_mean_mm": round(float(rain[box].mean()), 3),
            "wind_10m_max_m_s": round(float(wind[box].max()), 3),
        }
    return result


def build(root, output):
    objects = json.loads((root / "gefs-manifest.json").read_text())
    rows = []
    for obj in objects:
        index, grib = obj["index"], obj["grib"]
        read_checked(root, index)
        read_checked(root, grib)
        rows.append({
            "release_id": grib["release_id"],
            "issued_at": grib["issued_at"],
            "known_at": max(grib["known_at"], index["known_at"]),
            "valid_from": obj["valid_from"],
            "valid_to": grib["valid_to"],
            "source_url": grib["source_url"],
            "range_sha256": grib["sha256"],
            "index_sha256": index["sha256"],
            "member": obj["member"],
            "lead_hours": obj["lead_hours"],
            "regions": aggregate(root / grib["path"], grib["valid_to"]),
        })
    rows.sort(key=lambda row: (row["issued_at"], row["member"], row["lead_hours"]))
    write_json(output, {"schema": "gefs-operating-v1", "license": LICENSE, "boxes": REGIONS, "records": rows})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("additions", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/processed/gefs-operating-v1.json"))
    parser.add_argument("--fetch", action="store_true", help="Download NOAA indices and selected GRIB messages")
    args = parser.parse_args()
    if args.fetch:
        fetch(args.additions)
    build(args.additions, args.output)


if __name__ == "__main__":
    main()

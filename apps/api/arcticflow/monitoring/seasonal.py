"""Read the local evidence edition; freeze the applicable documents into each run."""
import json
from datetime import datetime, timedelta
from hashlib import sha256
from pathlib import Path

from contracts.event_replan import SeasonalNotice


def archive_path():
    root = Path(__file__).resolve()
    for parent in root.parents:
        for folder in ("processed", "data/processed"):
            path = parent / folder / "seasonal-evidence-v1.json"
            if path.is_file():
                return path
    raise FileNotFoundError("Не найден локальный выпуск сезонных свидетельств")


def evidence_at(as_of):
    path = archive_path()
    archive = json.loads(path.read_bytes())
    exercise = path.with_name("air-demonstration-evidence-v1.json")
    try:
        content = exercise.read_bytes()
    except FileNotFoundError:
        training_records = []
    else:
        source_digest = f"sha256:{sha256(content).hexdigest()}"
        training_records = [row | {"sha256": source_digest} for row in json.loads(content)["records"]]
    return {**archive, "records": [row for row in [*archive["records"], *training_records]
                                   if max(datetime.fromisoformat(row[k]) for k in ("known_at", "issued_at")) <= as_of]}


def notices_at(case, as_of, shift=0, edition=None):
    sections = {leg.section_id for trip in case.trips for leg in trip.path.legs}
    notices = []
    for row in (edition if edition is not None else evidence_at(as_of))["records"]:
        if row["section_id"] not in sections:
            continue
        period = row["validity"]
        start = datetime.fromisoformat(period["start"])
        end = datetime.fromisoformat(period["end"]) if period["end"] else None
        description = row["restriction"]
        if shift and row["measure"] == "stable_ice_onset":
            start += timedelta(days=shift)
            end = end + timedelta(days=shift) if end else None
            description = f"Контрольный сдвиг исходного окна на {shift} сут. {description}"
        notices.append(SeasonalNotice(
            source_sha256=row["sha256"], availability_basis=row["availability_basis"],
            publication_as_listed=row.get("publication_as_listed"), release_id=row["record_id"], section_id=row["section_id"], measure=row["measure"],
            authority=row["authority"], state=row.get("state"), known_at=row["known_at"],
            start=start, end=end,
            gross_limit_kg=row["value"] if row["measure"] == "road_gross_mass_limit_kg" else None,
            spacing_m=row["coverage"].get("minimum_vehicle_spacing_m"),
            source_ref=f'{row["release_id"]} · {row["source_url"]}', restriction=description,
        ))
    return notices

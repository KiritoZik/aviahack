"""Audit the code paths of the ice scenario and the operational clearance."""

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from arcticflow.monitoring.carrier_replay import DEMO_OBSERVATION, input_pair, replay_observation
from contracts.decision import Bundle, Evidence, Period
from forecast.hydrometeo import HydroArchive, hydrometeo_view
from forecast.ice import FIRST_FLOATING_ICE
from forecast.operating import read_operating_archive
from forecast.waterway import WaterwayArchive
from logistics.routing.event_replan import solve_event_replan
from logistics.routing.event_replan_fixture import prepare_carrier_case

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data/synthetic"
PROCESSED = ROOT / "data/processed"
DEFAULT_OUTPUT = ROOT / "docs/defense/evidence/ice-scenarios.json"
CUTOFF = datetime.fromisoformat("2026-09-22T00:00:00Z")


def bundle_from(scenario_id):
    values = json.loads((DATA / f"{scenario_id}.json").read_bytes())
    allocations = DATA / f"{scenario_id}.allocation.json"
    if allocations.exists():
        values["allocation"] = json.loads(allocations.read_bytes())
    return Bundle.model_validate(values)


def summarize(result):
    plan = next((p for p in result.plans if p.strategy == "critical"), result.baseline)
    return {
        "status": result.status,
        "delivered_kg": plan.delivered_kg,
        "remaining_kg": plan.remaining_kg,
        "routes": [
            {
                "path_id": trip.path_id,
                "status": trip.status,
                "ice_limits": [row.model_dump(mode="json") for row in trip.leg_limits if row.limit_kind == "ice"],
            } for trip in result.trips
        ],
    }


def controlled_ice_effect(yana):
    case = prepare_carrier_case(yana)
    leg = case.trips[0].path.legs[0]
    event = replay_observation(DEMO_OBSERVATION)
    with patch.dict(os.environ, {"ARCTICFLOW_GEFS_PATH": str(PROCESSED / "gefs-operating-v1.json")}):
        _, inputs = input_pair(yana, event.known_at, event, [])
    period = Period(start=leg.start, end=max(t.path.legs[-1].end for t in case.trips))
    report = Evidence(
        kind="forecast", segment=leg.segment, measure=FIRST_FLOATING_ICE, unit="интервал дат",
        value="во время обоих рейсов", issued_at=inputs.as_of, known_at=inputs.as_of,
        period=period, source_ref="Синтетическое контрольное свидетельство", quality="Инъекция только для проверки",
    )
    variants = {
        "archived_evidence_only": inputs,
        "same_section_known": inputs.model_copy(update={"reports": [*inputs.reports, report]}),
        "neighbouring_section_known": inputs.model_copy(update={
            "reports": [*inputs.reports, report.model_copy(update={"segment": "Контрольный соседний участок"})],
        }),
        "same_section_available_one_second_later": inputs.model_copy(update={
            "reports": [*inputs.reports, report.model_copy(update={
                "known_at": report.known_at + timedelta(seconds=1),
            })],
        }),
        "classified_ice_limit_overlapping_voyages": inputs.model_copy(update={
            "scenarios": [
                scenario.model_copy(update={
                    "conditions": [
                        condition.model_copy(update={"ice_status": "limited"})
                        if condition.weather_lead_hours is not None and condition.segment == leg.segment
                        else condition
                        for condition in scenario.conditions
                    ],
                }) for scenario in inputs.scenarios
            ],
        }),
    }
    output = {key: summarize(solve_event_replan(data)) for key, data in variants.items()}
    baseline = output["archived_evidence_only"]
    assert baseline["delivered_kg"] == 8000 and not any(r["ice_limits"] for r in baseline["routes"])
    assert output["neighbouring_section_known"] == baseline
    assert output["same_section_available_one_second_later"] == baseline
    uncertainty = output["same_section_known"]
    assert uncertainty["status"] == "conditional" and uncertainty["delivered_kg"] == 0
    assert all(any(row["status"] == "unknown" for row in route["ice_limits"]) for route in uncertainty["routes"])
    exclusion = output["classified_ice_limit_overlapping_voyages"]
    assert exclusion["status"] == "closed" and exclusion["delivered_kg"] == 0
    assert all(any(row["max_kg"] == 0 for row in route["ice_limits"]) for route in exclusion["routes"])
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    gefs = read_operating_archive(PROCESSED / "gefs-operating-v1.json")
    hydro_archive = HydroArchive.model_validate_json((PROCESSED / "hydrometeo-v1.json").read_bytes())
    waterway = WaterwayArchive.model_validate_json((PROCESSED / "waterway-evidence-v1.json").read_bytes())
    types = Counter((row.kind, row.measure) for row in waterway.records)
    views = {}
    for scenario_id in ("yana-food-v2", "demo-indigirka-coal-v1"):
        bundle = bundle_from(scenario_id)
        view = hydrometeo_view(bundle, "audit", CUTOFF, None, operating_archive=gefs)
        assert view.ice_probability is None and len(view.ice_weather_scenarios) == 9
        assert all(row.known_at <= CUTOFF for row in view.ice_weather_scenarios)
        assert {row.weather_lead_hours for row in view.ice_weather_scenarios} == {24, 48, 72}
        assert {row.weight for row in view.ice_weather_scenarios} == {1}
        assert {row.weather_release_id for row in view.ice_weather_scenarios} == {"gefs-2026092118"}
        views[scenario_id] = view.model_dump(mode="json", include={
            "segment", "ice_advisories", "ice_probability", "ice_reason",
            "ice_weather_scenarios", "weather_forecast",
        })
    output = {
        "cutoff": CUTOFF.isoformat(),
        "archive_coverage": hydro_archive.coverage.model_dump(mode="json"),
        "waterway_measure_counts": {f"{kind}/{measure}": count for (kind, measure), count in sorted(types.items())},
        "archive_views": views,
        "synthetic_constraint_injections": controlled_ice_effect(bundle_from("yana-food-v2")),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Оба коридора: по 9 погодных сценариев и 5 опытов с допуском на Яне.")


if __name__ == "__main__":
    main()

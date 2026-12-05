"""Reproduce the defense arithmetic from raw scenario tables and compare with Python and HTTP."""

import argparse
import hashlib
import itertools
import json
import math
import subprocess
from datetime import datetime, timedelta
from fractions import Fraction
from pathlib import Path
from urllib.request import Request, urlopen

from arcticflow.monitoring.carrier_replay import DEMO_OBSERVATION, calculate_preview, input_pair, replay_observation
from contracts.decision import Bundle
from forecast.operating import get_operating_archive, select_weather
from forecast.river import forecast
from logistics.evaluation.economics import project
from logistics.routing.event_replan import solve_event_replan

DATA = Path("data/synthetic")
STRATEGIES = ("critical", "direct_cost", "total_cost")
TOTAL_FIELDS = ("delivered_kg", "remaining_kg", "direct_cost_rub", "shortfall_cost_rub", "total_cost_rub")


def read(path):
    return json.loads(Path(path).read_bytes())


def http(origin, path, body=None):
    request = Request(origin + "/api/v1/" + path,
                      data=None if body is None else json.dumps(body).encode(),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=15) as result:
        return json.load(result)


def totals(plan):
    return {key: plan[key] for key in TOTAL_FIELDS}


def money(delivered, demand, direct, prices):
    remaining = [kg - got for kg, got in zip(demand, delivered)]
    shortfall = sum(left * value for left, value in zip(remaining, prices))
    return dict(zip(TOTAL_FIELDS, (sum(delivered), sum(remaining), direct, shortfall, direct + shortfall)))


def proof_yana(raw, manifest, rule, depth, demand_override=None):
    departures = [manifest["demands"][0]["shipment"]["baseline"],
                  next(p for p in raw["shipment"]["alternatives"] if p["id"] == "yana-reserve")]
    lots = [d["shipment"] for d in manifest["demands"]]
    demand = demand_override or [lot["mass_kg"] for lot in lots]
    density = [Fraction(str(lot["volume_m3"])) / lot["mass_kg"] for lot in lots]
    planned = [d["planned_kg"] for d in manifest["demands"]] if not demand_override else [1000, 1000, 2000]
    ships = [next(r for r in raw["resources"] if r["id"] == path["legs"][0]["resources"][0]) for path in departures]
    fixed = [entry["fixed_cost_rub"] for entry in rule["trips"]]
    variable = [entry["rate_rub_kg"] for entry in departures]
    unit = rule["unit_kg"]
    prices = [rule["shortfall_rates"][str(lot["priority"])] for lot in lots]
    limits = []
    for path, ship, curve in zip(departures, ships, rule["trips"]):
        allowed_draft = Fraction(str(depth)) - 100 * Fraction(str(path["legs"][0]["margin_m"]))
        available = ship["capacity_kg"] * (allowed_draft - curve["empty_draft_cm"]) / (curve["full_draft_cm"] - curve["empty_draft_cm"])
        limits.append(min(ship["capacity_kg"], max(0, math.floor(available / unit) * unit)))
    baseline = []
    for qty, per_kg in zip(planned, density):
        available_kg = limits[0] - sum(baseline)
        available_m3 = ships[0]["capacity_m3"] - sum(a * b for a, b in zip(baseline, density))
        baseline.append(min(qty, available_kg, math.floor(available_m3 / per_kg)) // unit * unit)
    reserve_allowed = baseline != planned
    reserve_food_kg = min(limits[1], math.floor(ships[1]["capacity_m3"] / density[0])) // unit * unit

    def cost(load, j):
        return 0 if load == 0 else fixed[j] + variable[j] * load

    candidates = []
    reserve_masses = range(0, reserve_food_kg + unit, unit) if reserve_allowed else (0,)
    for shared in itertools.product(*(range(0, min(kg, limits[0]) + unit, unit) for kg in demand)):
        if sum(shared) > limits[0] or sum(kg * m3 for kg, m3 in zip(shared, density)) > ships[0]["capacity_m3"]:
            continue
        for reserve in reserve_masses:
            delivered = (shared[0] + reserve, *shared[1:])
            if delivered[0] > demand[0]:
                continue
            result = money(delivered, demand, cost(sum(shared), 0) + cost(reserve, 1), prices)
            candidates.append((delivered, shared, reserve, result))

    def rank(candidate, policy):
        delivered, shared, reserve, result = candidate
        minus = tuple(-n for n in delivered)
        exposure = sum(shared) + 2 * reserve
        direct, full = result["direct_cost_rub"], result["total_cost_rub"]
        return minus[:2] + {
            "critical": (minus, exposure, full, reserve > 0),
            "direct_cost": (direct, minus, reserve > 0, exposure),
            "total_cost": (full, minus, reserve > 0, exposure),
        }[policy]

    plans = {policy: min(candidates, key=lambda c: rank(c, policy))[3] for policy in STRATEGIES}
    volume = plans["critical"]["delivered_kg"]
    matched = [c for c in candidates if c[3]["delivered_kg"] == volume]
    same_volume = {policy: min(matched, key=lambda c: rank(c, policy))[3] for policy in STRATEGIES}
    return {"baseline": money(baseline, demand, cost(sum(baseline), 0), prices),
            "plans": plans, "same_volume": same_volume, "depth_limits_kg": limits,
            "reserve_food_kg": reserve_food_kg, "assignments_considered": len(candidates)}


def verify_yana(result, expected):
    assert totals(result["baseline"]) == expected["baseline"]
    assert {p["strategy"]: totals(p) for p in result["plans"]} == expected["plans"]
    assert {p["strategy"]: totals(p) for p in result["same_volume_plans"]} == expected["same_volume"]
    assert result["search"]["enumerated"] == expected["assignments_considered"]


def verify_pilot(stage, mass, api):
    budget = {"pilot": ((80 + 40 + 20) * 12500 + 4 * 12500 + 3 * 50000 + 4 * 12500 + 300000),
              "scale": (60 * 12500 + 12 * 12500 + 4 * 50000 + 100000)}[stage]
    computed = project(stage, mass).model_dump(mode="json")
    assert computed == http(api, f"pilot/economics?stage={stage}&cohort_t={mass}")
    assert computed["it_cost_rub"] == budget == sum(computed["budget_rub"].values())
    assert computed["logistics_before_rub"] == mass * 35000
    assert computed["timely_before_kg"] == mass * 850
    assert computed["emergency_before_kg"] == mass * 50
    for row, (replacement, gain, air, ground, early) in zip(
        computed["cases"], ((Fraction(1, 5), Fraction(3, 100), 160000, 80000, 15000),
                            (Fraction(1, 2), Fraction(6, 100), 240000, 60000, 10000)),
    ):
        changed = Fraction(5, 100) * mass * replacement
        accelerated = mass * gain
        savings = changed * (air - ground) - accelerated * early
        assert row["replaced_kg"] == changed * 1000
        assert row["emergency_air_kg"] == (Fraction(5, 100) * mass - changed) * 1000
        assert row["timely_kg"] == (Fraction(85, 100) * mass + accelerated) * 1000
        assert row["logistics_savings_rub"] == savings
        assert row["logistics_cost_rub"] == mass * 35000 - savings
        assert row["net_effect_rub"] == savings - budget
        assert row["break_even_cohort_t"] == math.ceil(budget / (savings / mass))
    return computed


def route_times(path, resources):
    first_leg = path["legs"][0]
    starts = [datetime.fromisoformat(first_leg["start"])]
    for resource_id in {rid for leg in path["legs"] for rid in leg["resources"]}:
        used_legs = [leg for leg in path["legs"] if resource_id in leg["resources"]]
        starts.append(datetime.fromisoformat(used_legs[0]["start"]) - timedelta(hours=resources[resource_id]["approach_h"]))
    latest = min(starts) - timedelta(hours=path["mobilize_h"])
    return latest.isoformat().replace("+00:00", "Z"), path["legs"][-1]["end"]


def summarize_result(result):
    def plan_summary(plan):
        return {key: value for key, value in plan.items() if key != "moves"} | {
            "moves": [{key: value for key, value in move.items() if key != "trip_configuration"} for move in plan["moves"]],
        }

    return {"as_of": result["as_of"], "revision": result["revision"], "status": result["status"],
            "search": result["search"], "hard_floor_kg": result["hard_floor_kg"], "trips": result["trips"],
            "baseline": plan_summary(result["baseline"]), "plans": [plan_summary(p) for p in result["plans"]],
            "same_volume_plans": [{"strategy": p["strategy"], **totals(p)} for p in result["same_volume_plans"]]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8080")
    args = parser.parse_args()
    sid = "yana-food-v2"
    source = DATA / f"{sid}.json"
    allocation = DATA / f"{sid}.allocation.json"
    rules = DATA / "carrier" / f"{sid}.json"
    raw, manifest, case_rules = map(read, (source, allocation, rules))
    scenario = Bundle.model_validate(raw | {"allocation": manifest})
    observation = DEMO_OBSERVATION
    cutoff = observation.known_at
    demo = http(args.api, "carrier/demo")
    calculations = {}
    for depth in (104, 93):
        measured = replay_observation(observation.model_copy(update={"depth_cm": depth}))
        before, after = input_pair(scenario, cutoff, measured, [])
        computed = calculate_preview(before, after, measured).model_dump(mode="json")
        remote = demo["preview"] if depth == 104 else http(
            args.api, "carrier/preview?reference=true", demo["observation"] | {"depth_cm": depth},
        )
        assert computed == remote
        manual = proof_yana(raw, manifest, case_rules, depth)
        verify_yana(remote["after"], manual)
        expected_times = {}
        for route in [manifest["demands"][0]["shipment"]["baseline"], *raw["shipment"]["alternatives"]]:
            if route["id"] in {"yana-shared-voyage", "yana-reserve"}:
                expected_times[route["id"]] = route_times(route, {r["id"]: r for r in raw["resources"]})
        for check in remote["after"]["trips"]:
            assert (check["latest_start"], check["acceptance_at"]) == expected_times[check["path_id"]]
        calculations[str(depth)] = {"manual": manual, "result": summarize_result(remote["after"])}

    mixed, _ = input_pair(scenario, cutoff, None, [])
    mixed = mixed.model_copy(deep=True)
    for demand in mixed.manifest.demands[:2]:
        demand.shipment.mass_kg, demand.shipment.volume_m3, demand.planned_kg = 1000, 2.0, 1000
    mixed_result = solve_event_replan(mixed).model_dump(mode="json")
    synthetic_manual = proof_yana(raw, manifest, case_rules, 135, [1000, 1000, 3000])
    verify_yana(mixed_result, synthetic_manual)

    ind = "demo-indigirka-coal-v1"
    b = Bundle.model_validate_json((DATA / f"{ind}.json").read_bytes())
    at = datetime.fromisoformat("2026-09-22T00:00:00Z")
    before, after = input_pair(b, at, None, [])
    ind_output = calculate_preview(before, after, None).after.model_dump(mode="json")
    routes = {route.id: route for route in [b.shipment.baseline, *b.shipment.alternatives]}
    accepted = b.receipts[0].kg
    remaining = b.shipment.mass_kg - accepted
    regular = b.shipment.mass_kg - b.shipment.reserve_kg - accepted
    reserve = b.shipment.reserve_kg
    direct_cost = round(regular * routes["direct"].rate_rub_kg)
    lighter_cost = round(reserve * routes["lighter"].rate_rub_kg)
    expected_ind = money([regular + reserve], [remaining], direct_cost + lighter_cost, [20])
    assert totals(ind_output["plans"][0]) == expected_ind
    assert totals(ind_output["baseline"]) == money([regular], [remaining], direct_cost, [20])
    raw_ind = read(DATA / f"{ind}.json")
    raw_paths = {path["id"]: path for path in [raw_ind["shipment"]["baseline"], *raw_ind["shipment"]["alternatives"]]}
    raw_fleet = {r["id"]: r for r in raw_ind["resources"]}
    transfer = next(leg for leg in raw_paths["lighter"]["legs"] if leg["operation"] == "transfer")
    hours = (datetime.fromisoformat(transfer["end"]) - datetime.fromisoformat(transfer["start"])).total_seconds() / 3600
    assert transfer["transfer_kg_h"] * hours == 48000
    for check in ind_output["trips"]:
        assert (check["latest_start"], check["acceptance_at"]) == route_times(raw_paths[check["path_id"]], raw_fleet)

    water = forecast(scenario.hydro[0], cutoff)
    weather = select_weather(get_operating_archive(), cutoff)
    output = {"revision": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
              "input_sha256": {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in (
                  source, allocation, rules, DATA / f"{ind}.json", DATA / "carrier" / f"{ind}.json",
                  Path("data/processed/gefs-operating-v1.json"))},
              "cutoff": cutoff.isoformat(), "weather_release": weather[0]["release_id"],
              "weather_basis": [{key: row[key] for key in ("member", "lead_hours", "known_at", "valid_to", "source_url")} | {
                  "wind_10m_max_m_s": row["regions"]["yana"]["wind_10m_max_m_s"],
              } for row in weather],
              "before_observation": summarize_result(demo["preview"]["before"]),
              "water": {str(day): {name: getattr(row, name) for name in ("value", "lower", "weight", "n")}
                        for day, row in water.depths.items()},
              "yana": calculations, "equal_volume_control": synthetic_manual,
              "indigirka": {"manual": expected_ind, "computed": summarize_result(ind_output)},
              "pilot": {stage: verify_pilot(stage, mass, args.api) for stage, mass in (("pilot", 200), ("scale", 2000))}}
    print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

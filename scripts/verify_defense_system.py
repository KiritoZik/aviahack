"""Read-only public HTTP checks for the defense. Run against a seeded local Compose."""
import argparse
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


def capture(base_url):
    def get(path, **query):
        url = base_url.rstrip("/") + "/api/v1/" + path
        if query:
            url += "?" + urlencode(query)
        with urlopen(url, timeout=30) as response:
            return json.load(response)

    demo = get("carrier/demo")
    after = demo["preview"]["after"]
    before = demo["preview"]["before"]
    query = dict(point="ust-kuyga", cargo="food")
    timeline = get("scenarios/yana-food-v2/diagnostics", as_of="2026-10-20T00:00:00Z", **query)
    economics = {stage: get("pilot/economics", stage=stage) for stage in ("pilot", "scale")}
    def totals(plan):
        return {key: plan[key] for key in ("strategy", "delivered_kg", "remaining_kg", "direct_cost_rub",
                                          "shortfall_cost_rub", "total_cost_rub", "latest_start", "acceptance_at")}
    result = {
        "health": get("health"),
        "published_scenarios": sorted(row["id"] for row in get("scenarios")),
        "demo": {"as_of": demo["as_of"], "observation": demo["observation"],
                 "prior_baseline": totals(before["baseline"]), "baseline": totals(after["baseline"]),
                 "policies": [totals(plan) for plan in after["plans"]], "search": after["search"],
                 "comparison_kg": after["comparison_volume_kg"], "release_and_costs": after["plans"][0]["scenario_costs"]},
        "diagnostics": {k: timeline[k] for k in ("first_signal", "manifest_known_at", "basin_summaries")},
        "economics": economics,
    }
    critical = next(p for p in after["plans"] if p["strategy"] == "critical")
    assert (critical["delivered_kg"], critical["remaining_kg"], critical["direct_cost_rub"],
            critical["total_cost_rub"]) == (8000, 7000, 169000, 589000)
    assert timeline["first_signal"]["at"] < timeline["manifest_known_at"]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.write_text(json.dumps(capture(args.base_url), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

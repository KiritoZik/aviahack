#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

frontend_address=$(docker compose port frontend 80)
case "$frontend_address" in
  127.0.0.1:*) ;;
  *) printf 'Unexpected frontend address: %s\n' "$frontend_address" >&2; exit 1 ;;
esac
base_url="http://$frontend_address"

curl -fsS "$base_url/" | grep -q '<title>Северный Альянс — диспетчерская перевозчика</title>'
expected_health=$(cat data/fixtures/health.json)
curl -fsS "$base_url/api/v1/health" |
  docker compose exec -T backend python -c 'import json, sys; assert json.load(sys.stdin) == json.loads(sys.argv[1])' "$expected_health"
curl -fsS "$base_url/api/v1/scenarios" |
  docker compose exec -T backend python -c '
import json, sys
from pathlib import Path
expected = json.loads(Path("/app/data/catalog.json").read_text())
rows = {row["id"]: row for row in json.load(sys.stdin)}
published = {row["id"]: row for row in expected if Path("/app/data", row["id"] + ".outcomes.json").is_file()}
from sqlalchemy import select
from arcticflow.db import engine
from arcticflow.monitoring.catalog import release_query
for sid in list(rows):
    if "-copy-" in sid:
        row = rows.pop(sid)
        with engine.connect() as conn:
            copy = conn.execute(release_query(sid, None)).mappings().one()["bundle"]
        assert copy["carrier_template"] in published
        assert (row["default_point"], row["default_cargo"]) == (copy["shipment"]["point"], copy["shipment"]["cargo"])
for row in rows.values():
    bundle = json.loads(Path("/app/data", row["id"] + ".json").read_text())
    assert row.pop("default_point") == bundle["shipment"]["point"]
    assert row.pop("default_cargo") == bundle["shipment"]["cargo"]
assert published == rows
'
curl -fsS "$base_url/api/openapi.json" |
  docker compose exec -T backend python -c '
import json, sys
paths = json.load(sys.stdin)["paths"]
pilot = "/api/v1/scenarios/{scenario_id}/pilot-log"
carrier = "/api/v1/carrier/"
protected_writes = {carrier + part for part in ("events", "snapshots", "jobs", "jobs/{identifier}/retry", "planning-runs", "decisions", "execution-events", "demo-copies")}
public_carrier = {carrier + part for part in ("demo", "preview", "sounding-reaches", "seasonal-preview")}
assert {"/api/v1/scenarios", pilot, carrier + "planning-runs/{run_id}"} | public_carrier <= paths.keys()
assert protected_writes <= paths.keys()
for name, operations in paths.items():
    expected = {"get", "post"} if name in {pilot, carrier + "resource-events"} else {"post"} if name in protected_writes | {carrier + "preview"} else {"get"}
    assert set(operations) == expected, name
    if name == pilot or (name.startswith(carrier) and name not in public_carrier):
        assert all(operation["security"] == [{"LocalPilot": []}] for operation in operations.values()), name
    if name in public_carrier:
        assert all("security" not in operation for operation in operations.values()), name
'
docker compose exec -T backend python -c "import forecast; from logistics import risks, routing, evaluation"
printf 'Северный Альянс — интерфейс, API, OpenAPI и загрузка сценариев прошли проверку.\n'

scenario="$base_url/api/v1/scenarios/demo-indigirka-coal-v1"
early='as_of=2026-09-22T00:00:00Z&point=belaya-gora&cargo=coal'
late='as_of=2026-09-24T00:00:00Z&point=belaya-gora&cargo=coal'
curl -fsS "$scenario/snapshot?$early" |
  docker compose exec -T backend python -c '
import json, sys
view = json.load(sys.stdin)
revision = view.pop("revision")
assert len(revision) == 64 and view["snapshot_id"].endswith("/" + revision)
view["snapshot_id"] = view["snapshot_id"].removesuffix("/" + revision)
assert view == json.loads(sys.argv[1])
' "$(cat data/fixtures/decision-early.json)"
curl -fsS "$scenario/snapshot?$late" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert v["totals"]["accepted_kg"]==40000 and v["risk"]["status"]=="no_solution"'
curl -fsS "$scenario/evaluation?$early" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert v["baseline_kg"]==80000 and v["later"] and v["alternatives"][0]["deadline_kg"]==120000'
printf 'Северный Альянс — срезы и ретроспектива прошли проверку.\n'

yana="$base_url/api/v1/scenarios/yana-food-v2"
early_yana='as_of=2026-09-22T00:00:00Z&point=ust-kuyga&cargo=food'
late_yana='as_of=2026-10-20T00:00:00Z&point=ust-kuyga&cargo=food'
curl -fsS "$yana/snapshot?$early_yana" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert {f["value_t"] for f in v["published_facts"]} == {50,90} and v["risk"]["strategies"][0]["deadline_kg"] == 8000'
curl -fsS "$yana/snapshot?$late_yana" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert {148860,122520,89030} <= {f["value_t"] for f in v["published_facts"]} and v["totals"]["accepted_kg"] == sum(r["kg"] for r in v["receipts"] if r["kind"] == "final" and r["node"] == v["point"])'
printf 'Северный Альянс — опубликованные показатели отфильтрованы по дате среза.\n'

# Adjacent minutes outside the catalog presets must produce different route assignments.
for pair in '06:00:00 8000 112000' '06:01:00 4000 44000'; do
  set -- $pair
  curl -fsS "$yana/snapshot?as_of=2026-09-22T${1}Z&point=ust-kuyga&cargo=food" |
    docker compose exec -T backend python -c '
import json, sys
snapshot = json.load(sys.stdin)
route = snapshot["risk"]["strategies"][0]
assert snapshot["as_of"] == sys.argv[1]
assert (route["deadline_kg"], route["total_cost_rub"]) == (int(sys.argv[2]), int(sys.argv[3]))
' "2026-09-22T${1}Z" "$2" "$3"
done
printf 'Северный Альянс — пересчёт в 06:00 и 06:01 UTC прошёл проверку.\n'

# Follow the same immutable revision from the dispatcher view to retrospective evidence.
revision=$(curl -fsS "$yana/snapshot?$early_yana" |
  docker compose exec -T backend python -c '
import json, sys
v = json.load(sys.stdin)
a = v["allocation"]
assert [r["adjusted_kg"] for r in a["rows"]] == [8000, 1000, 0]
assert [r["baseline_kg"] for r in a["rows"]] == [4000, 3000, 2000]
assert a["adjusted"]["remaining_kg"] == 6000 and a["adjusted"]["loaded_m3"] == 18
assert v["risk"]["slack_h"] == 6 and v["totals"]["accepted_kg"] == 0
assert all(e["kind"] != "historical_outcome" for e in v["evidence"])
print(v["revision"])
')
curl -fsS "$yana/evaluation?$early_yana&revision=$revision" |
  docker compose exec -T backend python -c '
import json, sys
v = json.load(sys.stdin)
assert v["snapshot_id"].endswith("/" + sys.argv[1])
by_path = {(c["path_id"], c["target_date"]): c for c in v["hydro_checks"]}
main = by_path["yana-main", "2026-09-24"]
shallow = by_path["yana-shallow", "2026-09-23"]
assert main["actual_depth_cm"] == 135 and main["required_depth_cm"] == 175 and main["actual_passable"] is False
assert shallow["actual_depth_cm"] == 155 and shallow["required_depth_cm"] == 120 and shallow["actual_passable"] is True
assert main["n"] and main["actual_source_ref"] and main["actual_available_at"] > main["forecast_issued_at"]
' "$revision"
printf 'Северный Альянс — грузы и глубины проверены на одной ревизии.\n'

# Exercise authorization through Nginx without writing to the working database.
docker compose exec -T backend python - <<'PY'
import json
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from arcticflow.monitoring.pilot_credentials import pilot_token

scenario = "http://frontend/api/v1/scenarios/yana-food-v2"
params = {"as_of": "2026-09-22T00:00:00Z", "point": "ust-kuyga", "cargo": "food"}
with urlopen(f"{scenario}/snapshot?{urlencode(params)}", timeout=10) as response:
    view = json.load(response)
query = urlencode(params | {"snapshot_id": view["snapshot_id"], "revision": view["revision"]})
url = f"{scenario}/pilot-log?{query}"
try:
    urlopen(url, timeout=10)
except HTTPError as error:
    assert error.code == 401
else:
    raise AssertionError("Pilot journal is accessible without a key")
token = pilot_token()
assert token
request = Request(url, headers={"Authorization": f"Bearer {token}"})
with urlopen(request, timeout=10) as response:
    journal = json.load(response)
assert journal["comparison"]["recommendation"]["deadline_kg"] == 8000
PY

# POST, idempotency and conflicts use a fresh local SQLite file in the container.
docker compose exec -T -e ARCTICFLOW_TEST_CATALOG=/app/data/catalog.json backend python - < tests/test_pilot_log.py
printf 'Северный Альянс — доступ к журналу, проверка ревизии и запись в изолированную базу прошли проверку.\n'

# Verify all projections through the same HTTP origin as the dispatcher.
docker compose exec -T backend python - <<'PY'
import json
from urllib.parse import urlencode
from urllib.request import urlopen


def get(path, **filters):
    query = "?" + urlencode(filters) if filters else ""
    with urlopen("http://frontend/api/v1/" + path + query, timeout=20) as response:
        return json.load(response)


root = "scenarios/yana-food-v2/"
filters = dict(point="ust-kuyga", cargo="food", as_of="2026-09-22T00:00:00Z")
early = get(root + "snapshot", **filters)
filters["revision"] = early["revision"]
probability = {w["path_id"]: w for w in early["depth_windows"]}
assert (probability["yana-shallow"]["matching_cases"], probability["yana-shallow"]["calibration_cases"]) == (41, 44)
diagnosis = get(root + "diagnostics", **filters)
assert diagnosis["first_signal"]["at"] == "2026-09-21T00:00:00Z"
assert diagnosis["first_signal"]["hours_to_deadline"] == 86
assert not diagnosis["basin_summaries"]
review = get(root + "evaluation", **filters)
row = next(d for d in review["hydro_validation"] if d["target_date"] == "2026-09-25")
assert (row["cautious_depth_cm"], row["actual_depth_cm"]) == (110, 105)
filters["as_of"] = "2026-09-24T00:00:00Z"
late = get(root + "snapshot", **filters)
cost_plan = next(p for p in late["contingency"]["plans"] if p["strategy"] == "cost")
assert (cost_plan["deadline_kg"], cost_plan["remaining_kg"], len(cost_plan["moves"])) == (5500, 2500, 2)
meteo = get(root + "hydrometeo", as_of=filters["as_of"], revision=early["revision"], historical="true")
assert meteo["ice_probability"] is None and meteo["research"] is None
assert any(row["measure"] == "measured_depth" for row in meteo["waterway_outcomes"])
quality = get("water-quality")
depth = next(row for row in quality["series"] if row["id"] == "yana-depth")
assert [item["lead_days"] for item in depth["horizons"]] == [1, 3, 5]
station = get("scenarios/demo-indigirka-coal-v1/station-forecast", as_of="2026-09-22T00:00:00Z", point="belaya-gora")
assert station["latest"]["level_cm"] == 499 and len(station["forecast"]["daily"]) == 7
budget = get("pilot/economics", stage="scale", cohort_t=2000)
assert [c["net_effect_rub"] for c in budget["cases"]] == [-500000, 6600000]
PY
printf 'Северный Альянс — диагностика, глубины, резервные рейсы и экономика пилота прошли проверку.\n'

# Exercise the reproducible preview and reject an unauthenticated write at the gateway.
docker compose exec -T backend python - <<'PY'
import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

base = "http://frontend/api/v1/carrier/"
with urlopen(base + "demo", timeout=20) as response:
    demo = json.load(response)
assert demo["label"] == "Северный Альянс"
before = demo["preview"]["before"]
after = demo["preview"]["after"]
assert [before["baseline"]["delivered_kg"], after["baseline"]["delivered_kg"]] == [9000, 4000]
assert {plan["strategy"] for plan in after["plans"]} == {"critical", "direct_cost", "total_cost"}
assert all((plan["delivered_kg"], plan["direct_cost_rub"], plan["total_cost_rub"]) == (8000, 169000, 589000) for plan in after["plans"])
body = json.dumps(demo["observation"]).encode()
headers = {"Content-Type": "application/json"}
with urlopen(Request(base + "preview?as_of=2026-09-22T01:00:00Z", data=body, headers=headers), timeout=20) as response:
    before_publication = json.load(response)
assert before_publication["event"] is None and before_publication["before"] == before_publication["after"]
try:
    urlopen(Request(base + "events", data=body, headers=headers), timeout=20)
except HTTPError as error:
    assert error.code == 401
else:
    raise AssertionError("Carrier events require LocalPilot authorization")
PY
printf 'Северный Альянс — пересчёт по новому промеру и права записи проверены через Nginx.\n'

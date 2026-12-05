#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

frontend_address=$(docker compose port frontend 80)
case "$frontend_address" in
  127.0.0.1:*) ;;
  *) printf 'Unexpected frontend address: %s\n' "$frontend_address" >&2; exit 1 ;;
esac
base_url="http://$frontend_address"

curl -fsS "$base_url/" | grep -q '<title>ArcticFlow — диспетчерская северного завоза</title>'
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
assert published == rows
'
curl -fsS "$base_url/api/openapi.json" |
  docker compose exec -T backend python -c '
import json, sys
paths = json.load(sys.stdin)["paths"]
assert "/api/v1/scenarios" in paths and all(set(route) == {"get"} for route in paths.values())
'
docker compose exec -T backend python -c "import forecast; from logistics import risks, routing, evaluation"
printf 'ArcticFlow: frontend, API, OpenAPI and PostgreSQL scenario seed passed.\n'

scenario="$base_url/api/v1/scenarios/demo-indigirka-coal-v1"
early='as_of=2026-09-22T00:00:00Z&point=belaya-gora&cargo=coal'
late='as_of=2026-09-24T00:00:00Z&point=belaya-gora&cargo=coal'
curl -fsS "$scenario/snapshot?$early" |
  docker compose exec -T backend python -c 'import json,sys; assert json.load(sys.stdin)==json.loads(sys.argv[1])' "$(cat data/fixtures/decision-early.json)"
curl -fsS "$scenario/snapshot?$late" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert v["totals"]["accepted_kg"]==40000 and v["risk"]["status"]=="no_solution"'
curl -fsS "$scenario/evaluation?$early" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert v["baseline_kg"]==80000 and v["later"] and v["alternatives"][0]["deadline_kg"]==120000'
printf 'ArcticFlow: decision snapshots and evaluation passed.\n'

yana="$base_url/api/v1/scenarios/yana-food-v2"
early_yana='as_of=2026-09-22T00:00:00Z&point=ust-kuyga&cargo=food'
late_yana='as_of=2026-10-20T00:00:00Z&point=ust-kuyga&cargo=food'
curl -fsS "$yana/snapshot?$early_yana" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert {f["value_t"] for f in v["published_facts"]} == {50,90} and v["risk"]["strategies"][0]["deadline_kg"] == 8000'
curl -fsS "$yana/snapshot?$late_yana" |
  docker compose exec -T backend python -c 'import json,sys; v=json.load(sys.stdin); assert {148860,122520,89030} <= {f["value_t"] for f in v["published_facts"]} and v["totals"]["accepted_kg"] == 0'
printf 'ArcticFlow: observer views and date-scoped published totals passed.\n'

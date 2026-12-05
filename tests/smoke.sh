#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

frontend_address=$(docker compose port frontend 80)
case "$frontend_address" in
  127.0.0.1:*) ;;
  *) printf 'Unexpected frontend address: %s\n' "$frontend_address" >&2; exit 1 ;;
esac
base_url="http://$frontend_address"

curl -fsS "$base_url/" | grep -q '<title>ArcticFlow</title>'
expected_health=$(cat data/fixtures/health.json)
curl -fsS "$base_url/api/v1/health" |
  docker compose exec -T backend python -c 'import json, sys; assert json.load(sys.stdin) == json.loads(sys.argv[1])' "$expected_health"
curl -fsS "$base_url/api/v1/scenarios" |
  docker compose exec -T backend python -c '
import json, sys
from pathlib import Path
expected = json.loads(Path("/app/data/catalog.json").read_text())
assert json.load(sys.stdin) == sorted(expected, key=lambda row: row["id"])
'
curl -fsS "$base_url/api/openapi.json" |
  docker compose exec -T backend python -c '
import json, sys
assert "/api/v1/scenarios" in json.load(sys.stdin)["paths"]
'
docker compose exec -T backend python -c "import forecast; from logistics import risks, routing, evaluation"
printf 'ArcticFlow: frontend, API, OpenAPI and PostgreSQL scenario seed passed.\n'

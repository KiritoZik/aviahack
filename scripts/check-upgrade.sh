#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project="arcticflow-upgrade-$(date +%s)-$$"
export COMPOSE_PROJECT_NAME="$project"
export ARCTICFLOW_PORT=0
trap 'docker compose down -v --remove-orphans >&2' EXIT
docker compose up -d --wait db
docker compose run --build --no-deps --rm -T \
    -v "$PWD/data/fixtures/postgres-0007-history.json.gz:/tmp/history.json.gz:ro" \
    migrate python - < tests/postgres_upgrade.py

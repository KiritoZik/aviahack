#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
project="arcticflow-check-$(date +%s)-$$"
export COMPOSE_PROJECT_NAME="$project"
export ARCTICFLOW_PORT=0
# All volumes removed here are created by this invocation under its unique project name.
trap 'docker compose down -v --remove-orphans >&2' EXIT
docker compose up --build --wait
docker compose exec -T backend python - < tests/postgres_replanning.py
docker compose stop worker
docker compose exec -T backend python - < tests/postgres_job_retry.py

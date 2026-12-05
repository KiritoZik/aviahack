#!/bin/bash
set -euo pipefail

cd -- "$(dirname -- "$0")"
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin"

if ! command -v npm >/dev/null; then
    echo "Установите Node.js 24 LTS для сборки ArcticFlow." >&2
    exit 1
fi

demo_python=${ARCTICFLOW_PYTHON:-"$PWD/.venv/arcticflow-demo/bin/python"}
if [[ -z "${ARCTICFLOW_PYTHON:-}" && ! -x "$demo_python" ]]; then
    base_python=$(command -v python3.12 || true)
    if [[ -z "$base_python" ]] && command -v uv >/dev/null; then
        base_python=$(uv python find 3.12 2>/dev/null || true)
    fi
    base_python=${base_python:-python3}
    if ! "$base_python" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
        echo "Установите Python 3.12 или новее." >&2
        exit 1
    fi
    "$base_python" -m venv "${demo_python%/bin/python}"
fi

if ! "$demo_python" -c 'import fastapi, pydantic, sqlalchemy, uvicorn' 2>/dev/null; then
    "$demo_python" -m pip install -r apps/api/requirements-runtime.in
fi

if [[ ! -x apps/web/node_modules/.bin/vite ]]; then
    npm --prefix apps/web ci --no-audit --no-fund
fi
npm --prefix apps/web run build

export ARCTICFLOW_SQLITE_PATH=${ARCTICFLOW_SQLITE_PATH:-"$PWD/data/local/arcticflow.sqlite3"}
mkdir -p -- "$(dirname -- "$ARCTICFLOW_SQLITE_PATH")"
export PYTHONPATH="$PWD/apps/api:$PWD/packages"
exec "$demo_python" -m arcticflow.demo

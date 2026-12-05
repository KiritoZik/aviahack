#!/bin/sh
set -eu
exec "$(dirname "$0")/../tests/smoke.sh" "$@"

#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
umask 077
python3 scripts/setup_local_env.py
if [ -n "${COMPOSE_BIN:-}" ]; then
  exec "$COMPOSE_BIN" -p opentournament-lab3 -f compose.yaml -f lab3/compose.yaml "$@"
fi
exec docker compose -p opentournament-lab3 -f compose.yaml -f lab3/compose.yaml "${@}"

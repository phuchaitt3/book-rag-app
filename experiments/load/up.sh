#!/usr/bin/env bash
# Builds and starts the load-test stack, waits for it and seeds the books; prints the database's
# connection limits (total, reserved for superusers, reserved for a role).
set -eu
cd "$(dirname "$0")"
docker compose -p bookrag-load -f compose.yaml up -d --build
until curl -sf localhost:18000/readyz > /dev/null; do sleep 1; done
uv run --frozen python setup_data.py --api http://localhost:18000
docker exec bookrag-load-db-1 psql -U bookrag -d bookrag -tAc "show max_connections" \
  -c "show superuser_reserved_connections" -c "show reserved_connections"

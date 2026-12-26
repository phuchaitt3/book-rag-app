#!/usr/bin/env bash
# #466: does `docker stop` let answers finish when the API runs several processes?
#   ./stop_check.sh <processes> [streams]
# Answers take about 12.6 s here (0.2 s per word); the stop comes 4 s after they start.
set -eu
cd "$(dirname "$0")"; P=${1:-2}; N=${2:-8}
export LOAD_API_WORKERS=$P LOAD_API_CPUS=$P LOAD_API_MEM=1536m FAKE_TOKEN_DELAY=0.2
docker compose -p bookrag-load -f compose.yaml up -d --no-deps api > /dev/null 2>&1
until curl -sf localhost:18000/readyz > /dev/null; do sleep 1; done
sleep 5
BOOK=$(python -c "import json;print(json.load(open('.data/books.json'))[0])")
T=$(mktemp -d); trap 'rm -rf "$T"' EXIT
t0=$(date +%s)
for i in $(seq "$N"); do
  curl -sN -H 'X-Dev-User: load-user' -H 'Content-Type: application/json' \
    -d '{"question":"Ch\u1eef N\u00f4m l\u00e0 g\u00ec?","top_k":6}' -w '\nhttp=%{http_code} time=%{time_total}\n' \
    "localhost:18000/books/$BOOK/chat" > "$T/$i" 2>&1 &
done
sleep 4
grep -h '^http=[45]' "$T"/* || true
echo "streams started before the stop: $(grep -l 'event: ' "$T"/* | wc -l) of $N"
docker stop -t 30 bookrag-load-api-1 > /dev/null &
STOP=$!
sleep 2
echo "new request 2 s after the stop: $(curl -s -m 3 -o /dev/null -w 'http=%{http_code} curl_exit=%{exitcode}' localhost:18000/readyz || true)"
wait "$STOP"; echo "container stopped after $(( $(date +%s) - t0 - 4 )) s, $(docker inspect -f 'exit code {{.State.ExitCode}}' bookrag-load-api-1)"
wait
echo "finished with 'event: done': $(grep -l 'event: done' "$T"/* | wc -l) of $N; times: $(grep -ho 'time=.*' "$T"/* | tr '\n' ' ')"
docker logs bookrag-load-api-1 2>&1 | grep -E 'Shutting|Waiting|Finished server|Cancel|streams|ERROR' | tail -20

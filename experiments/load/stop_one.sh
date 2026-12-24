#!/usr/bin/env bash
# #472: stop one of two API containers under load, then start it again.
#   ./stop_one.sh <container number> <result name>
# 80 + 80 users, which one container carries, so a failure is the stop's fault, not overload.
set -eu
cd "$(dirname "$0")"; I=$1; NAME=$2
export K6_MEM=1g LOAD_API_URL=http://lb:8080
since=$(date +%s)
./run_step.sh chat "${USERS:-80}" "$NAME" > /dev/null 2>&1 &
RUN=$!
sleep "${STOP_AT:-35}"
{
  echo "stop $(date +%s.%N)"; docker stop -t 30 "bookrag-load-api-$I" > /dev/null
  echo "stopped $(date +%s.%N) $(docker inspect -f 'exit={{.State.ExitCode}}' "bookrag-load-api-$I")"
  sleep 10
  echo "start $(date +%s.%N)"; docker start "bookrag-load-api-$I" > /dev/null
  wait "$RUN" || true
  docker logs -t --since "$since" bookrag-load-lb-1 2>&1 | grep -E 'Health check|is UP|going DOWN|is DOWN' | grep -v WARNING || true
  docker logs --since "$since" "bookrag-load-api-$I" 2>&1 | grep -E 'streams|Cancel|ERROR|Traceback' || true
  ./chats_per_container.sh
  python - "results/$NAME.summary.json" <<'P'
import json, sys
m = json.load(open(sys.argv[1]))["metrics"]
print("checks passed", m["checks"]["passes"], "failed", m["checks"]["fails"])
for k in ("chat_start{phase:hold}", "chat_total{phase:hold}", "read_dur{phase:hold}"):
    print(k, "p95 ms", round(m[k]["p(95)"]))
P
} > "results/$NAME.txt" 2>&1
cat "results/$NAME.txt"

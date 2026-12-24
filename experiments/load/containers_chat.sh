#!/usr/bin/env bash
# #472: chat steps with 1 and 2 API containers (one process, one CPU each) behind the load balancer.
#   ./containers_chat.sh <round name> <container counts...>      e.g. ./containers_chat.sh r1 1 2
# STEPS overrides the steps (a smoke run: STEPS=5 HOLD=5s). Limits: docs/benchmarks/load-test.md.
set -eu
cd "$(dirname "$0")"; ROUND=$1; shift
export K6_MEM=1g LOAD_API_MEM=1536m LOAD_API_URL=http://lb:8080
dc() { docker compose -p bookrag-load -f compose.yaml -f compose.lb.yaml "$@"; }
for c in "$@"; do
  dc up -d --no-deps --force-recreate --scale "api=$c" api lb > /dev/null 2>&1
  until curl -sf localhost:18000/readyz > /dev/null; do sleep 1; done
  sleep 8  # every container found by DNS and past its health checks
  HOLD=15s ./run_step.sh chat 40 warmup > /dev/null 2>&1; rm -f results/warmup.*
  if [ "$c" = 1 ]; then steps="160 320"; else steps="160 320 640"; fi
  for n in ${STEPS:-$steps}; do
    name="chat-$n-${c}c-$ROUND"
    ./run_step.sh chat "$n" "$name" > /dev/null 2>&1 || true
    echo "$(date +%T) $name $(grep -o 'k6 exit=[0-9]*' "results/$name.k6.txt")"
    sleep 10
  done
  ./chats_per_container.sh | tee "results/split-${c}c-$ROUND.txt"
done

#!/usr/bin/env bash
# #466: chat steps with 1, 2 and 4 API processes, one CPU per process, on one seeded database.
#   ./processes_chat.sh <round name> <process counts...>      e.g. ./processes_chat.sh r1 1 2 4
# STEPS overrides the steps (a smoke run: STEPS=5 HOLD=5s). Limits: docs/benchmarks/load-test.md.
set -eu
cd "$(dirname "$0")"; ROUND=$1; shift
export K6_MEM=1g
for p in "$@"; do
  export LOAD_API_WORKERS=$p LOAD_API_CPUS=$p LOAD_API_MEM=1536m
  docker compose -p bookrag-load -f compose.yaml up -d --no-deps api > /dev/null 2>&1
  until curl -sf localhost:18000/readyz > /dev/null; do sleep 1; done
  sleep 5
  HOLD=15s ./run_step.sh chat 40 warmup > /dev/null 2>&1; rm -f results/warmup.*
  for n in ${STEPS:-160 320 640}; do
    name="chat-$n-${p}p-$ROUND"
    ./run_step.sh chat "$n" "$name" > /dev/null 2>&1 || true
    echo "$(date +%T) $name $(grep -o 'k6 exit=[0-9]*' "results/$name.k6.txt")"
    sleep 10
  done
done

#!/usr/bin/env bash
# #467: upload steps 4 and 8 per configuration, each on emptied tables.
#   ./worker_steps.sh <round name> <workers>x<jobs> ...      e.g. ./worker_steps.sh r1 1x1 1x4 4x1
# STEPS overrides the steps (a smoke run: STEPS=1). Limits: docs/benchmarks/load-test.md.
set -eu
cd "$(dirname "$0")"; ROUND=$1; shift
for c in "$@"; do
  for r in ${STEPS:-4 8}; do
    uv run --frozen python worker_bench.py up "$c"
    sleep 5
    name="upload-$r-$c-$ROUND"
    ./run_step.sh upload "$r" "$name" > /dev/null 2>&1 || true
    echo "$(date +%T) $name $(grep -o 'k6 exit=[0-9]*' "results/$name.k6.txt")"
  done
done

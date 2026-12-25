#!/usr/bin/env bash
# Do uploads slow down questions (#515, step 2)? Uses the stack of answers.sh, started with
#   gpu_run.py hold --wait --purpose 515-uploads -- "C:/Program Files/Git/bin/bash.exe" answers.sh up gpu
#   ./uploads.sh <round> <pages> <arm...>   e.g. ./uploads.sh r1 400 alone 32 4 2
# An arm is `alone` or the number of chunks per embedding request. The round's number draws the
# moments of the questions. A finished arm is skipped, so a stopped round can go on.
# Criteria: docs/benchmarks/uploads-and-questions.md. AT_LEAST=3 and few pages make a smoke run.
set -eu
cd "$(dirname "$0")"; OUT="$PWD/results/uploads"; mkdir -p "$OUT"
. ./hardware.sh
round=$1 pages=$2; shift 2
FILES="-f compose.yaml -f compose.lb.yaml -f compose.answers.yaml"
hardware > "$OUT/hardware-$round.txt" 2>&1
grep -q "mains power: True" "$OUT/hardware-$round.txt" || { echo "on battery: plug the laptop in first"; exit 1; }

for arm in "$@"; do
  name="$arm-$round"; [ -f "$OUT/$name.json" ] && continue
  for try in 1 2 3 4; do
    book=""
    if [ "$arm" != alone ]; then
      LOAD_EMBED_BATCH_SIZE=$arm docker compose -p bookrag-load $FILES up -d --no-deps --force-recreate worker > /dev/null 2>&1
      uv run --frozen python -c "import sys, pathlib, setup_data as s; pathlib.Path('.data/big.pdf').write_bytes(s.make_pdf($pages, seed=$RANDOM, start=$(date +%s)))"
      book="--book /load/.data/big.pdf"
    fi
    echo "== $name, try $try"
    MSYS_NO_PATHCONV=1 docker run --rm --name "uploads-$name" --network bookrag-load_default \
      -v "$PWD:/load:ro" -v "$OUT:/out" bookrag-load-api python /load/upload_load.py $book \
      --out "/out/$name" --questions "$name-$try" --seed "${round//[^0-9]/}" --at-least "${AT_LEAST:-70}"
    python -c "import json,sys; sys.exit(json.load(open(sys.argv[1]))['all']['sent_late_p95'] > 0.1)" \
      "results/uploads/$name.json" && break
    echo "$name: disturbed, the driver was late (try $try)"
    for f in json jsonl; do mv "results/uploads/$name.$f" "results/uploads/$name.disturbed$try.$f"; done
    [ "$try" = 4 ] && { echo "$name: disturbed 4 times, stopping"; exit 1; }
  done
done

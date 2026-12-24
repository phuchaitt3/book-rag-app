#!/usr/bin/env bash
# The answer-limit test (#408): two API containers, one Redis, real models in one Ollama.
#   ./answers.sh up [gpu]                      start and seed (through the GPU lock, see below)
#   ./answers.sh capacity <tag> 1 2 4 8 16 32  answers per second by answers in flight, no limit
#   ./answers.sh round <r1|r2> <limit> <capacity per second>   overload and bursts, every arm
#   ./answers.sh down
# Start:  gpu_run.py hold --wait --purpose 408-answers -- "C:/Program Files/Git/bin/bash.exe" answers.sh up gpu
#         (on Windows a plain `bash` started by Python is the WSL one, which has no docker)
# Criteria and rules: docs/benchmarks/load-test.md. HOLD=5 AT_LEAST=2 makes a smoke run.
set -eu
cd "$(dirname "$0")"; OUT="$PWD/results/answers"; mkdir -p "$OUT"
export LOAD_API_MEM=1536m
FILES="-f compose.yaml -f compose.lb.yaml -f compose.answers.yaml"
if [ "${2:-}" = gpu ] && [ "$1" = up ]; then FILES="$FILES -f compose.answers.gpu.yaml"; fi
dc() { docker compose -p bookrag-load $FILES "$@"; }

ready() { until curl -sf localhost:18000/readyz > /dev/null; do sleep 1; done; sleep 8; }

arm() {  # <limit> <wait>: new API containers with these settings; Ollama and the data stay
  LOAD_ANSWER_LIMIT=$1 LOAD_ANSWER_WAIT=$2 dc up -d --no-deps --force-recreate --scale api=2 api lb > /dev/null 2>&1
  ready
}

drive() {  # <name> <driver arguments...>; repeated up to 3 times when the driver itself was late
  local name=$1 try; shift
  for try in 1 2 3 4; do
    MSYS_NO_PATHCONV=1 docker run --rm --name "answers-$name" --network bookrag-load_default \
      -v "$PWD:/load:ro" -v "$OUT:/out" bookrag-load-api python /load/answer_load.py "$@" \
      --out "/out/$name" --questions "$name-$try"
    python -c "import json,sys; sys.exit(json.load(open(sys.argv[1]))['all']['sent_late_p95'] > 0.1)" \
      "results/answers/$name.json" && return 0
    echo "$name: disturbed, the driver was late (try $try)"
    for f in json jsonl; do mv "results/answers/$name.$f" "results/answers/$name.disturbed$try.$f"; done
  done
  echo "$name: disturbed 4 times, stopping"; return 1
}

case $1 in
  up)
    dc up -d --build --scale api=2
    ready
    # SEED=0 keeps the books of an earlier start (their volume outlives `down`).
    if [ "${SEED:-1}" = 1 ]; then uv run --frozen python setup_data.py --api http://localhost:18000; fi ;;
  down) dc down ;;  # the volumes stay; remove them when the task ends
  capacity)
    tag=$2; shift 2; arm 0 0
    {  # the hardware and the settings in force, read live
      date -Is; docker info --format '{{.NCPU}} CPUs, {{.MemTotal}} bytes for Docker'
      nvidia-smi --query-gpu=name,clocks.max.graphics,clocks.gr,power.limit --format=csv
      python ~/claude-config/scripts/gpu_run.py cap status || true
      powershell -NoProfile -Command "(Get-CimInstance Win32_Processor | Select-Object Name,MaxClockSpeed,CurrentClockSpeed | Out-String).Trim()"
      docker exec bookrag-load-ollama-1 ollama ps
      docker logs bookrag-load-ollama-1 2>&1 | grep -o 'OLLAMA_NUM_PARALLEL:[0-9]*\|OLLAMA_MAX_QUEUE:[0-9]*' | sort -u
    } > "$OUT/hardware-$tag.txt" 2>&1
    for n in "$@"; do
      echo "== $tag, $n in flight"
      drive "capacity-$tag-$n" capacity --in-flight "$n" --seconds "${HOLD:-40}" --at-least "${AT_LEAST:-40}"
    done ;;
  round)
    r=$2 limit=$3 cap=$4 seed=${2#r}
    calc() { python -c "print($1)"; }
    over=$(calc "round(3 * $cap, 3)"); light=$(calc "round(0.3 * $cap, 3)")
    burst=$(calc "-(-3 * $limit // 2)"); every=$(calc "max(${HOLD:-30}, round(2 * $burst / $cap, 1))")
    arms="none refuse wait"; if [ "$r" = r2 ]; then arms="wait refuse none"; fi
    for a in $arms; do
      case $a in none) arm 0 0 ;; refuse) arm "$limit" 0 ;; wait) arm "$limit" 3 ;; esac
      echo "== overload $a $r"; drive "overload-$a-$r" overload --rate "$over" --seconds "${HOLD:-60}" --seed "$seed"
      [ "$a" = none ] && continue
      echo "== burst $a $r"; drive "burst-$a-$r" burst --rate "$light" --burst "$burst" --every "$every" --seed "$seed"
    done ;;
esac

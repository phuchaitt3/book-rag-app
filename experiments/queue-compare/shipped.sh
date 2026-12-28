#!/usr/bin/env bash
# Measures the shipped queue: `bash shipped.sh [smoke | repair]`. Build the images of ../load first.
set -euo pipefail
cd "$(dirname "$0")"
if [ "${1:-}" = smoke ]; then
  ramp="3 5 10,2000" sizes=1000 out=results/shipped-smoke.jsonl
elif [ "${1:-}" = repair ]; then
  ramp="" sizes=1000,10000,100000 out=results/shipped-repair.jsonl
else
  ramp="3 30 10,50,100,200,400" sizes=1000,10000,100000 out=results/shipped.jsonl
fi
compose="docker compose -f compose.shipped.yaml"
trap '$compose down -v' EXIT
$compose up -d
python3 - > "$out" <<'PY'
import json, pathlib, subprocess, time
info = json.loads(subprocess.check_output(["docker", "info", "--format", "{{json .}}"]))
cpuinfo = pathlib.Path("/proc/cpuinfo")
model = [x for x in cpuinfo.read_text().splitlines() if x.startswith("model name")] if cpuinfo.exists() else []
print(json.dumps({
    "part": "hardware",
    "at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
    "processor": model[0].split(":")[1].strip() if model else "unknown",
    "docker_cpus": info["NCPU"],
    "docker_memory_gb": round(info["MemTotal"] / 2**30, 1),
    "docker": info["ServerVersion"],
    "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
    "limits": "compose.shipped.yaml",
}))
PY
if [ -n "$ramp" ]; then
  $compose run --rm -T driver python shipped.py ramp $ramp | tee -a "$out"
fi
$compose logs --no-color worker | tail -20
$compose stop -t 30 worker
$compose run --rm -T driver python shipped.py repair $sizes | tee -a "$out"

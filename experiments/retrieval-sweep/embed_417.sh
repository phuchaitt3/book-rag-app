#!/bin/bash
# Vectors of the other chunk sizes (stage 3). From the repository root, under the GPU lock:
#   python ~/claude-config/scripts/gpu_run.py run --wait -- "C:/Program Files/Git/bin/bash.exe" \
#     experiments/retrieval-sweep/embed_417.sh
# A private Ollama, as in experiments/far-context/run_416.sh, stopped at the end.
cd "$(dirname "$0")/../.." || exit 6
export PYTHONUTF8=1
OLLAMA_HOST=127.0.0.1:11437 ollama serve >| experiments/retrieval-sweep/data/ollama.log 2>&1 &
OPID=$!
trap 'kill "$OPID" 2>/dev/null' EXIT
for _ in $(seq 1 30); do curl -sf 127.0.0.1:11437/api/version >/dev/null && break; sleep 1; done
uv run --with numpy python experiments/retrieval-sweep/sweep.py embed

#!/bin/bash
# Stage 4 of #417: response times. From the repository root, with Git Bash:
#   python ~/claude-config/scripts/gpu_run.py run --wait -- "C:/Program Files/Git/bin/bash.exe" \
#     experiments/retrieval-sweep/timing_417.sh
# LIMIT=2 tries every step. The reranker, the database and the answer model run one after another,
# so none shares the card or the processors with another; in the app they can.
cd "$(dirname "$0")/../.." || exit 6
export PYTHONUTF8=1
PY=(uv run --with numpy --with "tokenizers<1" python experiments/retrieval-sweep/timing.py)
TEI=$(sed -n 's/^ *image: \(.*text-embeddings-inference.*\)/\1/p' compose.reranker.yaml | tr -d '\r')
OLLAMA=$(sed -n 's/^ *image: \(ollama.*\)/\1/p' compose.ollama.yaml | head -1 | tr -d '\r')
OWNER=(--label com.book-rag-app.owner=b5c574-417)
trap 'docker rm -f sweep417-reranker sweep417-ollama >/dev/null 2>&1' EXIT
HARDWARE="$(date -Is)
$(powershell -NoProfile -Command "(Get-CimInstance Win32_Processor).Name")
processor cap on mains (hex percent):$(powercfg //query SCHEME_CURRENT SUB_PROCESSOR PROCTHROTTLEMAX | grep 'AC Power' | cut -d: -f2)
processor speed cap on mains (hex MHz):$(powercfg //qh SCHEME_CURRENT SUB_PROCESSOR PROCFREQMAX | grep 'AC Power' | cut -d: -f2)
$(python ~/claude-config/scripts/gpu_run.py cap status)
mains power: $(powershell -NoProfile -Command '(Get-CimInstance -Namespace root/wmi BatteryStatus).PowerOnline')
$(docker info --format '{{.NCPU}} processors and {{.MemTotal}} bytes for Docker {{.ServerVersion}}')
$(nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader)
commit $(git rev-parse --short HEAD)"
export HARDWARE
ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null && return; sleep 2; done; echo "no answer: $1"; exit 4; }

"${PY[@]}" search || exit 1

docker run -d --rm --name sweep417-reranker "${OWNER[@]}" --gpus all --memory 4g \
  -p 127.0.0.1:18416:80 -v tei-models:/data "$TEI" --model-id=BAAI/bge-reranker-v2-m3 \
  --dtype=float32 --max-batch-tokens=2048 --max-client-batch-size=64 >/dev/null || exit 3
ready 127.0.0.1:18416/health
"${PY[@]}" rerank || exit 2
docker rm -f sweep417-reranker >/dev/null

# No saved prompts: a question comes back with other values of top_k, and a prompt restored from
# memory would make the later ones look faster than a new question is.
docker run -d --rm --name sweep417-ollama "${OWNER[@]}" --gpus all -e LLAMA_ARG_CACHE_RAM=0 \
  -p 127.0.0.1:11437:11434 -v ollama-bench-models:/root/.ollama "$OLLAMA" >/dev/null || exit 3
ready 127.0.0.1:11437/api/version
curl -s 127.0.0.1:11437/api/tags | grep -q "qwen2.5:0.5b-instruct" || { echo "model missing"; exit 5; }
"${PY[@]}" first || exit 2
docker logs sweep417-ollama 2>&1 | grep -o "cached n_tokens = [0-9]*" | sort | uniq -c | sort -rn | head

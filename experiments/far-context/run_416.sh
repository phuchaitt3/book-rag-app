#!/bin/bash
# The run of #416 (PREREG-416.md). From the repository root, under the GPU lock, with Git Bash:
#   python ~/claude-config/scripts/gpu_run.py run --wait -- "C:/Program Files/Git/bin/bash.exe" \
#     experiments/far-context/run_416.sh [--limit N]
# The embedder is a private Ollama, stopped before the reranker starts, so they never share the card.
cd "$(dirname "$0")/../.." || exit 6
export PYTHONUTF8=1
PY=(uv run --with numpy --with "tokenizers<1" python experiments/far-context/run.py)
IMAGE=$(sed -n 's/^ *image: \(.*text-embeddings-inference.*\)/\1/p' compose.reranker.yaml | tr -d '\r')
mkdir -p experiments/far-context/data
cleanup() {
  [ -n "$OPID" ] && kill "$OPID" 2>/dev/null
  docker rm -f far416-reranker >/dev/null 2>&1
}
trap cleanup EXIT
if [ ! -f experiments/far-context/data/vectors.npz ]; then
  OLLAMA_HOST=127.0.0.1:11437 ollama serve >| experiments/far-context/data/ollama.log 2>&1 &
  OPID=$!
  for _ in $(seq 1 30); do curl -sf 127.0.0.1:11437/api/version >/dev/null && break; sleep 1; done
  "${PY[@]}" embed || exit 2
  kill "$OPID"; OPID=
fi
docker run -d --rm --name far416-reranker --label com.book-rag-app.owner=3c4abf-416 --gpus all \
  --memory 4g -p 127.0.0.1:18416:80 -v tei-models:/data "$IMAGE" \
  --model-id=BAAI/bge-reranker-v2-m3 --dtype=float32 --max-batch-tokens=2048 \
  --max-client-batch-size=64 >/dev/null || exit 3
for _ in $(seq 1 90); do curl -sf 127.0.0.1:18416/health >/dev/null && break; sleep 2; done
curl -sf 127.0.0.1:18416/health >/dev/null || { docker logs far416-reranker 2>&1 | tail -20; exit 4; }
echo "reranker ready $(date +%T)"
"${PY[@]}" search "$@" || exit 5
"${PY[@]}" score "$@"

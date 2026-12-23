#!/bin/bash
# The app runs of #461 (docs/benchmarks/e2e-real-model.md, "Re-measurement with the pg_textsearch
# keyword search"). Run under the GPU lock with Git Bash's full path:
#   python ~/claude-config/scripts/gpu_run.py run --wait -- "C:/Program Files/Git/bin/bash.exe" \
#     experiments/e2e/run_461.sh <log-prefix> upload|full
# upload: a new database, the book, the index-state check, the question vectors, and 5 questions
#   through every later step (written to <log-prefix>-smoke/). full: the real runs on that database.
# The embedder is a private Ollama on port 11437. Always tears down; the volumes stay.
cd "$(dirname "$0")/../.." || exit 6
P=$1 MODE=$2
PDF=${PDF:-../main/data/vsl.pdf}
export COMPOSE_PROJECT_NAME=pgts461 RERANKER_OWNER=461-pg-textsearch PYTHONUTF8=1
cat > "$P.override.yaml" <<'Y'
services:
  api:
    environment:
      OLLAMA_URL: http://host.docker.internal:11437
  worker:
    environment:
      OLLAMA_URL: http://host.docker.internal:11437
Y
dc() {
  docker compose -f compose.yaml -f compose.reranker.yaml -f experiments/e2e/refusal_off.yaml \
    -f "$P.override.yaml" "$@"
}
sql() { dc exec -T db psql -U bookrag -tAc "$1" | tr -d '\r'; }
cleanup() {
  dc logs --no-color api worker > "$P.$MODE.app.log" 2>&1
  echo "== teardown"; dc down 2>&1 | tail -3
  [ -n "$OPID" ] && kill "$OPID" 2>/dev/null
}
trap cleanup EXIT
api() { # api none|tei: restart the api with or without the reranker, and wait until it answers
  RERANKER_PROVIDER=$1 dc up -d --no-deps api 2>&1 | tail -1
  for _ in $(seq 1 60); do curl -sf 127.0.0.1:8000/readyz >/dev/null 2>&1 && break; sleep 2; done
  [ "$1" = none ] && return
  for _ in $(seq 1 120); do
    dc exec -T api python -c "import urllib.request as u; u.urlopen('http://reranker/health')" \
      >/dev/null 2>&1 && { echo "reranker ready"; return; }
    sleep 5
  done
  echo NO RERANKER; exit 7
}
OLLAMA_HOST=127.0.0.1:11437 OLLAMA_KEEP_ALIVE=60m ollama serve > "$P.ollama.log" 2>&1 &
OPID=$!
sleep 8
echo "commit $(git rev-parse --short HEAD), pdf $(sha256sum "$PDF" | cut -c1-8), start $(date +%T)"
RERANKER_PROVIDER=none dc up -d --build --scale web=0 --scale auth-migrate=0 2>&1 | tail -12
for _ in $(seq 1 120); do curl -sf 127.0.0.1:8000/readyz >/dev/null 2>&1 && break; sleep 5; done
echo "stack up $(date +%T)"
if [ "$MODE" = upload ]; then
  [ "$(sql 'select count(*) from books')" = 0 ] || { echo "DATABASE NOT EMPTY"; exit 8; }
  sql "alter table chunks set (autovacuum_enabled = false)"
  curl -sf -H "X-Dev-User: dev-user" -F "title=Viet Nam su luoc" \
    -F "file=@$PDF;type=application/pdf" 127.0.0.1:8000/books || { echo NO UPLOAD; exit 4; }
  echo
  START=$(date +%s)
  for _ in $(seq 1 180); do
    S=$(sql "select status from ingestion_jobs order by created_at desc limit 1")
    [ "$S" = succeeded ] && break; [ "$S" = failed ] && { echo INGEST FAILED; exit 3; }; sleep 5
  done
  echo "ingest $S after $(( $(date +%s) - START )) s"
fi
# A cold embedder takes longer to load than the app waits (20 s), so load it before any question.
curl -sf --max-time 300 127.0.0.1:11437/api/embed -d '{"model":"bge-m3","input":"a"}' >/dev/null \
  || { echo NO EMBEDDER; exit 16; }
BOOK_ID=$(sql "select id from books"); export BOOK_ID
echo "book $BOOK_ID, chunks $(sql 'select count(*) from chunks'), books $(sql 'select count(*) from books')"
[ "$(sql 'select count(*) from chunks where embedding is not null')" = 392 ] || { echo "NOT 392 CHUNKS"; exit 9; }
if [ "$MODE" = upload ]; then
  uv run python experiments/e2e/index_state.py save "$P.before.json" || exit 10
  sql "vacuum analyze chunks"
  uv run python experiments/e2e/index_state.py save "$P.after.json" || exit 10
  uv run python experiments/e2e/index_state.py compare "$P.before.json" "$P.after.json"
  sql "alter table chunks reset (autovacuum_enabled)"
  OLLAMA_URL=http://127.0.0.1:11437 uv run --with scipy python - "$P.question_vectors.npy" <<'V' || exit 11
import json, sys
import numpy as np
sys.path.insert(0, "experiments/e2e")
import gap
rows = [json.loads(x) for x in gap.QUESTIONS.read_text("utf-8").splitlines() if x]
v = np.asarray(gap.ollama_embed([r["question"] for r in rows if r["kind"] == "blind"]), dtype=np.float32)
np.save(sys.argv[1], v)
print("question vectors", v.shape)
V
  export LIMIT=5 OUT_DIR="$P-smoke"
fi
LABEL=461-no-rerank uv run python experiments/e2e/retrieval_check.py || exit 12
if [ "$MODE" = full ]; then
  uv run python experiments/e2e/retrieval_compare.py \
    experiments/e2e/results/retrieval-436-no-rerank.json experiments/e2e/results/retrieval-461-no-rerank.json
  python -c "import json,sys; h=json.load(open('experiments/e2e/results/retrieval-461-no-rerank.json'))['summary']['hit@5']; sys.exit(h < 88.9)" \
    || { echo "STOP LINE: Hit@5 below 88.9"; exit 20; }
fi
api tei
LABEL=461-rerank uv run python experiments/e2e/retrieval_check.py || exit 13
QUESTIONS=experiments/book-testset/questions.jsonl,experiments/abstain/questions.abstain.jsonl \
  LABEL=461-rerank uv run python experiments/e2e/abstain_scores.py || exit 14
echo "reranker fallbacks in the api log: $(dc logs api 2>&1 | grep -c 'reranker failed')"
echo "done $(date +%T)"

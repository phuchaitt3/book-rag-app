#!/bin/bash
# Retrieval-only run for #372. Run under the lock with Git Bash:
#   python ~/claude-config/scripts/gpu_run.py run --wait -- "C:/Program Files/Git/bin/bash.exe" experiments/abstain/run_372.sh <log-prefix>
# Needs the book PDF at $PDF (default: the #285 worktree's copy, SHA-256 e343ad1e...). The answer
# LLM is an unreachable address (the script closes the stream after the citations event); the
# embedder runs in a private Ollama on port 11437. Abstaining is off so every question returns
# passages. Always tears down (volumes stay).
cd "$(dirname "$0")/../.." || exit 6
PDF=${PDF:-../285-real-llm/experiments/e2e/data/vsl.pdf}
echo "pdf sha: $(sha256sum "$PDF" | cut -c1-16)"
export COMPOSE_PROJECT_NAME=retr372 LLM_PROVIDER=openai LLM_BASE_URL=http://host.docker.internal:9
export RERANKER_OWNER=372-retrieved
cat > $1.override.yaml <<'Y'
services:
  api:
    environment:
      OLLAMA_URL: http://host.docker.internal:11437
      CHAT_RATE_LIMIT: "0"
      ABSTAIN_BELOW_RERANKED: "-1"
      ABSTAIN_BELOW_FUSED: "-1"
  worker:
    environment:
      OLLAMA_URL: http://host.docker.internal:11437
Y
F="-f compose.yaml -f compose.reranker.yaml -f $1.override.yaml ${EXTRA_COMPOSE:+-f $EXTRA_COMPOSE}"
cleanup() {
  docker compose $F logs --no-color api > $1.api.log 2>&1
  echo "== teardown"; docker compose $F down 2>&1 | tail -3
  [ -n "$OPID" ] && kill $OPID 2>/dev/null
}
trap cleanup EXIT
OLLAMA_HOST=127.0.0.1:11437 OLLAMA_KEEP_ALIVE=30m ollama serve > $1.ollama.log 2>&1 &
OPID=$!
sleep 8
docker info >/dev/null 2>&1 || { echo NO DOCKER; exit 5; }
git rev-parse HEAD
docker compose $F up -d --build --scale web=0 2>&1 | tail -12
for i in $(seq 1 120); do curl -sf localhost:8000/readyz >/dev/null 2>&1 && break; sleep 5; done
if [ -n "$REUSE" ]; then
  # The book stays in the Compose volume after teardown: skip the upload and the wait.
  BOOK_ID=$(docker compose $F exec -T db psql -U bookrag -tAc "select id from books order by created_at desc limit 1" | tr -d '\r')
  echo "reusing book $BOOK_ID"
else
RESP=$(python - <<P
import urllib.request, json, uuid, os
b = uuid.uuid4().hex
pdf = open("$PDF", "rb").read()
body = (f"--{b}\r\nContent-Disposition: form-data; name=\"title\"\r\n\r\nViet Nam su luoc 372\r\n"
        f"--{b}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"vsl.pdf\"\r\n"
        f"Content-Type: application/pdf\r\n\r\n").encode() + pdf + f"\r\n--{b}--\r\n".encode()
r = urllib.request.Request("http://localhost:8000/books", data=body, headers={"X-Dev-User": "dev-user", "Content-Type": f"multipart/form-data; boundary={b}"})
print(urllib.request.urlopen(r, timeout=120).read().decode())
P
)
echo "upload: $RESP"
BOOK_ID=$(echo "$RESP" | python -c "import sys,json;print(json.load(sys.stdin)['book']['id'])")
[ -z "$BOOK_ID" ] && { echo NO BOOK; exit 4; }
START=$(date +%s)
for i in $(seq 1 240); do
  S=$(docker compose $F exec -T db psql -U bookrag -tAc "select status from ingestion_jobs order by created_at desc limit 1" 2>/dev/null)
  echo "job: $S"; [ "$S" = "succeeded" ] && break; [ "$S" = "failed" ] && { echo INGEST FAILED; exit 3; }; sleep 15
done
echo "ingest_s=$(( $(date +%s) - START )) book=$BOOK_ID"
fi
docker compose $F exec -T db psql -U bookrag -tAc "select count(*) from chunks where book_id='$BOOK_ID'"
BOOK_ID=$BOOK_ID PSQL="docker compose $F exec -T db psql -U bookrag -tAc" uv run python experiments/abstain/retrieve_372.py
echo "== api log reranker warnings: $(docker compose $F logs api 2>&1 | grep -ci 'rerank.*\(fail\|timeout\|error\)')"

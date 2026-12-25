#!/usr/bin/env bash
# Starts the stack of compose.yaml, loads the images into k3s, installs KEDA and seeds ten books.
# WEB=1 also loads the web app (checks.py).  Build first: docker build -t scale512-api:1 -f apps/api/Dockerfile .   (worker, infra/db likewise)
set -eu
cd "$(dirname "$0")"; export MSYS_NO_PATHCONV=1
K="docker exec -i scale512-k3s-1"
docker compose -p scale512 up -d --wait db s3 redis k3s
docker compose -p scale512 run --rm migrate > /dev/null
until $K kubectl get node 2> /dev/null | grep -q ' Ready'; do sleep 1; done
docker save scale512-api:1 scale512-worker:1 ${WEB:+scale512-web:1} | $K ctr -n k8s.io images import - > /dev/null
KEDA=https://github.com/kedacore/keda/releases/download/v2.21.2/keda-2.21.2-core.yaml
curl -sfL "$KEDA" -o .keda.yaml
echo "b012c7786cf7800800de03aacd4b76615ca8c3bd08e12ba7d0f52040982ae57c *.keda.yaml" | sha256sum -c - > /dev/null
$K kubectl apply --server-side -f - < .keda.yaml > /dev/null
$K kubectl apply -f /k8s/app.yaml
$K kubectl scale deploy/worker --replicas=1
$K kubectl -n keda wait deploy --all --for=condition=Available --timeout=240s
$K kubectl wait deploy --all --for=condition=Available --timeout=120s
until curl -sf localhost:18512/readyz > /dev/null; do sleep 1; done
uv run --frozen python ../load/setup_data.py --api http://localhost:18512
$K kubectl scale deploy/worker --replicas=0

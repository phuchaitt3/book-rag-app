#!/usr/bin/env bash
# Upload+ingestion ramp, same stop rule as ramp_chat.sh. A step starts only with an empty queue.
cd "$(dirname "$0")"; broke=0
pending() {
  docker exec bookrag-load-db-1 psql -U bookrag -d bookrag -tAc \
    "select count(*) from ingestion_jobs where status in ('queued','running')"
}
for r in 0.1 0.25 0.5 1 2; do
  until [ "$(pending)" = 0 ]; do sleep 10; done
  ./run_step.sh upload $r > /dev/null 2>&1
  rc=$(grep -o 'k6 exit=[0-9]*' results/upload-$r.k6.txt | cut -d= -f2)
  mem=$(grep -v ',k6-' results/upload-$r.stats.csv | awk -F, '{v=$5+0; if (v>m) m=v} END {print m+0}')
  echo "step $r exit=$rc max_mem=$mem% pending_after=$(pending)"
  [ "$broke" = 1 ] && break
  [ "${mem%.*}" -ge 90 ] && break
  [ "$rc" != 0 ] && broke=1
done

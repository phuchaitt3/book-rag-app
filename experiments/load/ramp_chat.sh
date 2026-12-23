#!/usr/bin/env bash
# Chat+reads ramp with the stop rule from docs/benchmarks/load-test.md section 2: a discarded
# warm-up at 5 users, then one step past the first break, or a container over 90% of its memory.
cd "$(dirname "$0")"; broke=0
./run_step.sh chat 5 warmup > /dev/null 2>&1; rm -f results/warmup.*
for n in 5 10 20 40 80 160 320; do
  ./run_step.sh chat $n > /dev/null 2>&1
  rc=$(grep -o 'k6 exit=[0-9]*' results/chat-$n.k6.txt | cut -d= -f2)
  mem=$(grep -v ',k6-' results/chat-$n.stats.csv | awk -F, '{v=$5+0; if (v>m) m=v} END {print m+0}')
  echo "step $n exit=$rc max_mem=$mem%"
  [ "$broke" = 1 ] && break
  [ "${mem%.*}" -ge 90 ] && break
  [ "$rc" != 0 ] && broke=1
done

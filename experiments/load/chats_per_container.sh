#!/usr/bin/env bash
# Chats answered by each API container since it started, read from each one's own /metrics (#472).
for id in $(docker ps -q -f label=com.docker.compose.project=bookrag-load -f label=com.docker.compose.service=api); do
  echo "$(docker inspect -f '{{.Name}}' "$id") chats=$(docker exec "$id" python -c "
import re, urllib.request
t = urllib.request.urlopen('http://localhost:8080/metrics').read().decode()
print(int(sum(float(v) for v in re.findall(r'^http_request_duration_seconds_count\{[^}]*/chat[^}]*\} (\S+)', t, re.M))))")"
done

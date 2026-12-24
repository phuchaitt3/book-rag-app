"""Do streamed answers arrive word by word through the load balancer (#472)?

For each answer: when the first and the last event with a word arrived, and the longest gap.
Run it inside the stack, where no Windows port forwarding is in the way:
  docker exec bookrag-load-api-1 python /load/stream_check.py http://lb:8080
"""

import json
import sys
import time
import urllib.request
from itertools import pairwise
from pathlib import Path

URL = sys.argv[1]
book = json.loads((Path(__file__).parent / ".data" / "books.json").read_text())[0]
body = json.dumps({"question": "Chữ Nôm là gì?", "top_k": 6}).encode()
headers = {"X-Dev-User": "load-user", "Content-Type": "application/json"}
for i in range(10):
    request = urllib.request.Request(f"{URL}/books/{book}/chat", data=body, headers=headers)
    start = time.perf_counter()
    times: list[float] = []
    done = False
    with urllib.request.urlopen(request, timeout=30) as response:
        while line := response.readline():
            if line.startswith(b"data:") and ("từ".encode() in line or b"t\\u1eeb" in line):
                times.append(time.perf_counter() - start)
            done = done or line.startswith(b"event: done")
    gaps = [b - a for a, b in pairwise(times)]
    print(
        f"answer {i + 1}: {len(times)} word events, first {times[0]:.2f} s, last {times[-1]:.2f} s,"
        f" longest gap {max(gaps) * 1000:.0f} ms, done={done}"
    )

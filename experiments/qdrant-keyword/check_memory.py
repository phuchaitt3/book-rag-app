r"""How much memory does the keyword index need in Qdrant (#618)? A first estimate, not a result.

Made-up chunks of 190 words and their 189 pairs. New pairs appear as often as in data/vsl.pdf (466
chunks: 87,467 pairs, 48,160 different; the number of different ones grew with exponent 0.88).
Continuing that rate over many books is a guess that is probably too high.

  uv run --no-project --with "psycopg[binary],pypdfium2,numpy" \
    python check_memory.py OUT NAME=URL=KIND...

NAME is the container. KIND is `text`, the full-text index with its words on disk, or `sparse`,
where each word is a number in a sparse vector. Both build one segment at a time. The memory
that Qdrant itself holds (without the file cache) is read every half second, for the peak.
"""

import json
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from check_filter import VOCABULARY
from check_terms import call

SINGLE, PAIRS = 190, 189
CHECKPOINTS = (12_000, 25_000, 40_000)
BATCH = 500


def container(name: str, command: str) -> str:
    done = subprocess.run(
        ["docker", "exec", name, "sh", "-c", command], capture_output=True, text=True, check=True
    )
    return done.stdout


def own_mib(name: str) -> int:
    stat = container(name, "cat /sys/fs/cgroup/memory.stat")
    return round(int(dict(line.split() for line in stat.splitlines())["anon"]) / 2**20)


def watch(name: str, peak: dict[str, int], stop: threading.Event) -> None:
    while not stop.wait(0.5):
        peak[name] = max(peak.get(name, 0), own_mib(name))


def pair_batch(
    rng: np.random.Generator, past: np.ndarray, used: int, known: int
) -> tuple[int, int]:
    """Fill the next pairs: new ones at the book's rate, else any earlier occurrence again."""
    n = BATCH * PAIRS
    rate = min(0.95, 0.88 * (48_160 / 87_467) * (max(used, 1) / 87_467) ** -0.12)
    fresh = rng.random(n) < rate if used else np.ones(n, bool)
    chosen = past[rng.integers(0, max(used, 1), n)]
    count = int(fresh.sum())
    chosen[fresh] = np.arange(known, known + count)
    past[used : used + n] = chosen
    return used + n, known + count


def main(out: Path, targets: list[str]) -> None:
    servers = [t.split("=") for t in targets]
    peak: dict[str, int] = {}
    stop = threading.Event()
    for name, _, _ in servers:
        threading.Thread(target=watch, args=(name, peak, stop), daemon=True).start()
    for _, url, kind in servers:
        call(url, "DELETE", "/collections/memory")
        body = {
            "vectors": {"size": 4, "distance": "Cosine"},
            "hnsw_config": {"m": 4, "ef_construct": 8},
            "optimizers_config": {
                "default_segment_number": 4,
                "indexing_threshold": 100,
                "max_optimization_threads": 1,
            },
            "on_disk_payload": True,
        }
        if kind == "sparse":
            body["sparse_vectors"] = {"terms": {"modifier": "idf", "index": {"on_disk": True}}}
        call(url, "PUT", "/collections/memory", body)
        if kind == "sparse":
            continue
        schema = {
            "type": "text",
            "tokenizer": "whitespace",
            "lowercase": False,
            "scoring": {"type": "bm25"},
            "memory": "cold",
        }
        path = "/collections/memory/index?wait=true"
        call(url, "PUT", path, {"field_name": "terms", "field_schema": schema})
    chance = 1 / np.arange(1, VOCABULARY + 1)
    chance /= chance.sum()
    rng = np.random.default_rng(618)
    past = np.zeros(max(CHECKPOINTS) * PAIRS, dtype=np.int64)
    used = known = 0
    rows = []
    with ThreadPoolExecutor(4) as pool:
        for start in range(0, max(CHECKPOINTS), BATCH):
            before = used
            used, known = pair_batch(rng, past, used, known)
            pairs = past[before:used].reshape(BATCH, PAIRS).tolist()
            single = rng.choice(VOCABULARY, size=(BATCH, SINGLE), p=chance).tolist()
            texts = [
                {
                    "id": start + i,
                    "vector": [1.0, i % 7, i % 11, i % 13],
                    # 12 letters, about the length of a real pair
                    "payload": {
                        "terms": " ".join([str(w) for w in s] + [f"pair{p:08d}" for p in pair])
                    },
                }
                for i, (s, pair) in enumerate(zip(single, pairs, strict=True))
            ]

            numbers = []
            for i, (s, pair) in enumerate(zip(single, pairs, strict=True)):
                # All chunks have the same length here, so the weight is only the count's part.
                ids, counts = np.unique(s + [VOCABULARY + p for p in pair], return_counts=True)
                weights = counts * 2.2 / (counts + 1.2)
                terms = {"indices": ids.tolist(), "values": weights.round(4).tolist()}
                numbers.append(
                    {"id": start + i, "vector": {"": texts[i]["vector"], "terms": terms}}
                )

            def put(server: list[str], texts: list = texts, numbers: list = numbers) -> None:
                points = numbers if server[2] == "sparse" else texts
                call(server[1], "PUT", "/collections/memory/points?wait=true", {"points": points})

            list(pool.map(put, servers))
            if start + BATCH not in CHECKPOINTS:
                continue
            for name, url, kind in servers:
                while call(url, "GET", "/collections/memory")["result"]["status"] != "green":
                    time.sleep(1)
                time.sleep(3)
                size = container(name, "du -sm /qdrant/storage/collections/memory").split()[0]
                row = {
                    "version": call(url, "GET", "/")["version"],
                    "index": kind,
                    "chunks": start + BATCH,
                    "different_pairs": known,
                    "own_memory_mib": own_mib(name),
                    "highest_own_memory_mib": peak[name],
                    "disk_mib": int(size),
                }
                rows.append(row)
                print(json.dumps(row), flush=True)
                out.write_text(json.dumps(rows, indent=1) + "\n")
    stop.set()
    time.sleep(1)
    for name, _, _ in servers:
        subprocess.run(["docker", "restart", name], capture_output=True, check=True)
    time.sleep(15)
    for name, url, kind in servers:
        while call(url, "GET", "/collections/memory")["result"]["status"] != "green":
            time.sleep(1)
        rows.append({"index": kind, "own_memory_mib_after_restart": own_mib(name)})
        print(json.dumps(rows[-1]), flush=True)
    out.write_text(json.dumps(rows, indent=1) + "\n")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2:])

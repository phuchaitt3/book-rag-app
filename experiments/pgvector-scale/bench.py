"""pgvector search recall and latency at up to 1 million chunks (#418). Runs in a Kaggle CPU kernel.

Cases and thresholds are fixed in PREREG-418.md. Searches go through the app's own
`SqlChunkSearcher`; the schema comes from the app's Alembic migrations. The dataset is the
Cohere `vi` Wikipedia embeddings (ready-made vectors, no model run). Dataset text and vectors are
never written to the results except in EXPLAIN plans, which stay in the (private) kernel output.

Run: python bench.py --small-size 1000 --steps 75,375,875 --seconds 60,60,300 --out results
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
from bench_lib import (
    MID_BOOKS,
    Book,
    K,
    cpu_info,
    kth_scores,
    layout,
    recall_from_kth,
    recall_one,
    rows_needed,
    summarize,
)

DATASET = "CohereLabs/wikipedia-2023-11-embed-multilingual-v3"
REVISION = "ade45fb52bd549f5e8c065636fe4160a43c2af36"
OWNER = "bench-user"
DSN = "postgresql://postgres@127.0.0.1:5432/bench"
ASYNC_DSN = "postgresql+asyncpg://postgres@127.0.0.1:5432/bench"
DIM = 1024
BOOK_BASE = 2 << 100
CHUNK_BASE = 1 << 100
HERE = Path(__file__).resolve().parent
ALEMBIC_INI = HERE / "api" / "alembic.ini"


def book_uuid(i: int) -> uuid.UUID:
    return uuid.UUID(int=BOOK_BASE + i)


def chunk_uuid(i: int) -> uuid.UUID:
    return uuid.UUID(int=CHUNK_BASE + i)


def chunk_index(u: uuid.UUID) -> int:
    return u.int - CHUNK_BASE


def say(*a: object) -> None:
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sh(cmd: str, timeout: int = 3600, check: bool = True) -> str:
    t = time.time()
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    out = (p.stdout + p.stderr).strip()
    say(f"$ {cmd} -> {p.returncode} ({time.time() - t:.0f}s) {out[-300:]!r}")
    if check and p.returncode:
        raise RuntimeError(f"{cmd} failed: {out[-800:]}")
    return out


class Stop(Exception):
    """A limit was hit (time, memory or disk): stop cleanly, keeping earlier results."""


@dataclass
class State:
    args: argparse.Namespace
    started: float
    results: dict


def meminfo() -> dict[str, int]:
    out = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        k, v = line.split(":", 1)
        out[k] = int(v.split()[0]) * 1024
    return out


def guard(st: State) -> None:
    if time.time() - st.started > st.args.max_hours * 3600:
        raise Stop(f"time limit of {st.args.max_hours} h")
    if meminfo()["MemAvailable"] < 2 * 2**30:
        raise Stop("under 2 GB of available RAM")
    if shutil.disk_usage(st.args.pgdata).free < 5 * 2**30:
        raise Stop("under 5 GB of free disk")


def save(st: State) -> None:
    out = Path(st.args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"results-{st.args.tag}.json").write_text(json.dumps(st.results, indent=1, default=str))


# ---------------------------------------------------------------- Postgres and the dataset


def setup_postgres(args: argparse.Namespace) -> dict:
    """Replace the cluster apt created with one on scratch disk; return the settings used."""
    shm_free = shutil.disk_usage("/dev/shm").free
    maintenance = 10 * 2**30
    workers = 3 if shm_free >= maintenance else 0
    sh("pg_dropcluster --stop 17 main", check=False)
    sh(f"pg_createcluster 17 main -d {args.pgdata} -- --auth-local=trust --auth-host=trust")
    conf = {
        "shared_buffers": "10GB",
        "maintenance_work_mem": "10GB",
        "max_parallel_maintenance_workers": workers,
        "max_connections": 300,
        # bulk-load settings of a throw-away database; search settings stay at their defaults
        "fsync": "off",
        "synchronous_commit": "off",
        "full_page_writes": "off",
        "wal_level": "minimal",
        "max_wal_senders": 0,
        "max_wal_size": "8GB",
        "checkpoint_timeout": "30min",
    }
    Path("/etc/postgresql/17/main/conf.d/bench.conf").write_text(
        "".join(f"{k} = '{v}'\n" for k, v in conf.items())
    )
    sh("pg_ctlcluster 17 main start")
    for _ in range(30):
        if subprocess.run("pg_isready -h 127.0.0.1", shell=True).returncode == 0:
            break
        time.sleep(1)
    sh('su postgres -c "createdb bench"')
    return {
        **conf,
        "dev_shm_free_bytes": shm_free,
        "postgres": sh("psql --version", check=False),
    }


def read_stream(need: int, cutoff: int) -> tuple[np.ndarray, list[str]]:
    """The first `need` rows with at least `cutoff` characters, in dataset order, vectors unit."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from huggingface_hub import HfApi, hf_hub_download

    files = sorted(
        f
        for f in HfApi().list_repo_files(DATASET, repo_type="dataset", revision=REVISION)
        if f.startswith("vi/")
    )

    def fetch(name: str) -> str:
        return hf_hub_download(
            DATASET, name, repo_type="dataset", revision=REVISION, local_dir="/tmp/hf"
        )

    vecs: list[np.ndarray] = []
    texts: list[str] = []
    with ThreadPoolExecutor(4) as pool:
        for i in range(0, len(files), 4):
            for path in pool.map(fetch, files[i : i + 4]):
                table = pq.read_table(path, columns=["text", "emb"])
                table = table.filter(pc.greater_equal(pc.utf8_length(table["text"]), cutoff))
                flat = table["emb"].combine_chunks().flatten().to_numpy(zero_copy_only=False)
                vecs.append(flat.astype(np.float32).reshape(len(table), DIM))
                texts += table["text"].to_pylist()
                os.remove(path)
            say(f"read {sum(len(v) for v in vecs)} rows after {i + 4} shards")
            if sum(len(v) for v in vecs) >= need:
                break
    matrix = np.concatenate(vecs)[:need]
    if len(matrix) < need:
        raise Stop(f"only {len(matrix)} rows with at least {cutoff} characters, need {need}")
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix, texts[:need]


@dataclass
class Corpus:
    books: list[Book]
    vectors: np.ndarray  # loaded chunks, global index order
    texts: list[str]
    book_of: np.ndarray
    ordinal: np.ndarray
    held_vec: np.ndarray
    held_text: list[str]
    held_by_book: dict[int, list[int]]


def build_corpus(stream: np.ndarray, texts: list[str], books: list[Book]) -> Corpus:
    n = sum(b.size for b in books)
    vectors = np.empty((n, DIM), dtype=np.float32)
    book_of = np.empty(n, dtype=np.int32)
    ordinal = np.empty(n, dtype=np.int32)
    loaded: list[str] = []
    held_rows: list[int] = []
    held_by_book: dict[int, list[int]] = {}
    p = 0
    for b in books:
        vectors[b.start : b.end] = stream[p : p + b.size]
        book_of[b.start : b.end] = b.index
        ordinal[b.start : b.end] = np.arange(b.size)
        loaded += texts[p : p + b.size]
        held_by_book[b.index] = list(range(len(held_rows), len(held_rows) + b.held))
        held_rows += list(range(p + b.size, p + b.size + b.held))
        p += b.size + b.held
    return Corpus(
        books, vectors, loaded, book_of, ordinal, stream[held_rows].copy(),
        [texts[i] for i in held_rows], held_by_book,
    )  # fmt: skip


# ---------------------------------------------------------------- loading


async def copy_step(corpus: Corpus, new: list[Book]) -> float:
    import asyncpg
    from pgvector.asyncpg import register_vector

    conns = []
    for _ in range(4):
        c = await asyncpg.connect(DSN)
        await register_vector(c)
        conns.append(c)
    await conns[0].copy_records_to_table(
        "books",
        columns=["id", "owner_id", "title"],
        records=[(book_uuid(b.index), OWNER, f"book {b.index}") for b in new],
    )
    lo, hi = new[0].start, new[-1].end
    batches = [(s, min(hi, s + 5000)) for s in range(lo, hi, 5000)]
    queue: asyncio.Queue = asyncio.Queue()
    for b in batches:
        queue.put_nowait(b)

    async def worker(conn) -> None:
        while not queue.empty():
            s, e = queue.get_nowait()
            records = [
                (
                    chunk_uuid(i),
                    book_uuid(int(corpus.book_of[i])),
                    int(corpus.ordinal[i]),
                    corpus.texts[i],
                    int(corpus.ordinal[i]),
                    corpus.vectors[i],
                )
                for i in range(s, e)
            ]
            await conn.copy_records_to_table(
                "chunks",
                columns=["id", "book_id", "ordinal", "text", "page", "embedding"],
                records=records,
            )

    t = time.perf_counter()
    await asyncio.gather(*(worker(c) for c in conns))
    for c in conns:
        await c.close()
    return time.perf_counter() - t


async def timed(conn, sql: str) -> float:
    t = time.perf_counter()
    await conn.execute(sql)
    return round(time.perf_counter() - t, 1)


async def build_indexes(conn) -> dict:
    out = {}
    out["hnsw_s"] = await timed(
        conn,
        "CREATE INDEX ix_chunks_embedding_hnsw ON chunks USING hnsw "
        "(embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)",
    )
    out["gin_tsv_s"] = await timed(conn, "CREATE INDEX ix_chunks_tsv ON chunks USING gin (tsv)")
    out["gin_tsv_bi_s"] = await timed(
        conn, "CREATE INDEX ix_chunks_tsv_bi ON chunks USING gin (tsv_bi)"
    )
    return out


async def sizes(conn) -> dict:
    out = {}
    for name in ("ix_chunks_embedding_hnsw", "ix_chunks_tsv", "ix_chunks_tsv_bi"):
        out[name + "_mb"] = round(await conn.fetchval(f"SELECT pg_relation_size('{name}')") / 1e6)
    out["table_mb"] = round(await conn.fetchval("SELECT pg_table_size('chunks')") / 1e6)
    out["book_terms_mb"] = round(await conn.fetchval("SELECT pg_table_size('book_terms')") / 1e6)
    return out


def postgres_rss() -> int:
    total = 0
    for pid in Path("/proc").iterdir():
        if pid.name.isdigit():
            try:
                if "postgres" in (pid / "comm").read_text():
                    for line in (pid / "status").read_text().splitlines():
                        if line.startswith("VmRSS"):
                            total += int(line.split()[1]) * 1024
            except OSError:
                pass
    return total


# ---------------------------------------------------------------- searching


class Tuned:
    """The app's searcher with extra `SET LOCAL` statements, to force or tune a plan."""

    def __init__(self, sessions, tune: list[str]) -> None:
        from book_rag_api.retrieval import SqlChunkSearcher

        class _Searcher(SqlChunkSearcher):
            async def _fetch(inner, stmt, setup=()):
                return await super()._fetch(stmt, [*tune, *setup])

        self.searcher = _Searcher(sessions)
        self.tune = tune


@dataclass
class Spec:
    books: list[int]
    qvec: np.ndarray
    qtext: str
    source: int


def first_words(text: str, n: int = 10) -> str:
    return " ".join(text.split()[:n])


def make_specs(case: str, n: int, rng: random.Random, c: Corpus, n_books: int) -> list[Spec]:
    small = [b.index for b in c.books[:n_books] if b.kind == "small"]
    mid = [b.index for b in c.books if b.kind == "mid"]
    specs = []
    for _ in range(n):
        if case == "A":
            books = [rng.choice(small)]
        elif case == "B":
            books = rng.sample(small, min(10, len(small)))
        elif case == "C":
            books = list(mid)
        else:  # "D": the one big book
            books = [0]
        src = rng.choice(books)
        h = rng.choice(c.held_by_book[src])
        specs.append(Spec(books, c.held_vec[h], first_words(c.held_text[h]), src))
    return specs


def ranges_of(c: Corpus, books: list[int]) -> list[tuple[int, int]]:
    return [(c.books[b].start, c.books[b].end) for b in books]


async def hybrid_call(searcher, spec: Spec) -> dict:
    """One request: vector and keyword search together, as `HybridRetriever` runs them."""
    ids = [book_uuid(b) for b in spec.books]

    async def leg(fn, *a):
        t = time.perf_counter()
        try:
            rows = await fn(*a, owner_id=OWNER)
        except Exception as exc:
            return None, (time.perf_counter() - t) * 1000, repr(exc)[:200]
        return rows, (time.perf_counter() - t) * 1000, None

    t0 = time.perf_counter()
    vec, kw = await asyncio.gather(
        leg(searcher.vector_search, ids, spec.qvec.tolist(), K),
        leg(searcher.text_search, ids, spec.qtext, K),
    )
    return {"vec": vec, "kw": kw, "total_ms": (time.perf_counter() - t0) * 1000}


async def run_rate(searcher, specs: list[Spec], qps: float) -> list[dict]:
    out: list[dict | None] = [None] * len(specs)

    async def one(i: int) -> None:
        out[i] = await hybrid_call(searcher, specs[i])

    tasks, start = [], time.perf_counter()
    for i in range(len(specs)):
        wait = i / qps - (time.perf_counter() - start)
        if wait > 0:
            await asyncio.sleep(wait)
        tasks.append(asyncio.create_task(one(i)))
    await asyncio.gather(*tasks)
    return [o for o in out if o is not None]


def latency_report(calls: list[dict]) -> dict:
    rep = {"total": summarize([c["total_ms"] for c in calls], 0)}
    for leg in ("vec", "kw"):
        ok = [c[leg][1] for c in calls if c[leg][0] is not None]
        errors = [c[leg][2] for c in calls if c[leg][0] is None]
        rep[leg] = summarize(ok, len(errors))
        if errors:
            rep[leg]["first_error"] = errors[0]
        rows = [len(c[leg][0]) for c in calls if c[leg][0] is not None]
        rep[leg]["rows_min"] = min(rows) if rows else None
        rep[leg]["rows_mean"] = round(sum(rows) / len(rows), 1) if rows else None
    return rep


def recall_report(c: Corpus, specs: list[Spec], calls: list[dict]) -> dict:
    scores, short = [], 0
    for spec, call in zip(specs, calls, strict=False):
        rows = call["vec"][0]
        if rows is None:
            scores.append(0.0)
            continue
        want = min(K, sum(c.books[b].size for b in spec.books))
        short += len(rows) < want
        scores.append(
            recall_one(
                c.vectors, ranges_of(c, spec.books), spec.qvec, [chunk_index(r.id) for r in rows]
            )
        )
    return {
        "recall_mean": round(float(np.mean(scores)), 4),
        "recall_min": round(float(np.min(scores)), 4),
        "calls_with_too_few_rows": short,
    }


class Capture:
    """Remembers the app's last vector and keyword statements, to run EXPLAIN on them."""

    def __init__(self, engine) -> None:
        from sqlalchemy import event

        self.last: dict[str, tuple[str, tuple]] = {}
        event.listen(engine.sync_engine, "before_cursor_execute", self._hook)

    def _hook(self, conn, cursor, statement, parameters, context, executemany) -> None:
        head = statement.lstrip()
        if head.startswith("WITH q AS"):
            self.last["kw"] = (statement, tuple(parameters))
        elif "<=>" in statement and "FROM chunks" in statement:
            self.last["vec"] = (statement, tuple(parameters))


async def explain(statement: str, params: tuple, settings: list[str]) -> str:
    import asyncpg

    conn = await asyncpg.connect(DSN)
    try:
        async with conn.transaction():
            for s in settings:
                await conn.execute(s)
            rows = await conn.fetch("EXPLAIN (ANALYZE, BUFFERS) " + statement, *params)
    finally:
        await conn.close()
    return "\n".join(r[0] for r in rows)


def plan_path(plan: str) -> str:
    return "hnsw" if "ix_chunks_embedding_hnsw" in plan else "exact"


def plan_facts(plan: str) -> dict:
    facts = {"path": plan_path(plan)}
    for key, pattern in (
        ("execution_ms", r"Execution Time: ([\d.]+) ms"),
        ("rows_removed_by_filter", r"Rows Removed by Filter: (\d+)"),
        ("bitmap_heap_rows", r"Bitmap Heap Scan on chunks.*?rows=(\d+)"),
    ):
        m = re.search(pattern, plan, re.S)
        facts[key] = float(m.group(1)) if m else None
    facts["uses_tsv_bi_index"] = "ix_chunks_tsv_bi" in plan
    return facts


async def explain_case(
    st: State, cap: Capture, tuned: Tuned, specs: list[Spec], label: str, leg: str = "vec"
) -> dict:
    """EXPLAIN (ANALYZE, BUFFERS) of the app's own statement for 10 queries; save the plans."""
    plans, facts = [], []
    settings = ["SET LOCAL hnsw.iterative_scan = strict_order", *tuned.tune]
    for spec in specs[:10]:
        ids = [book_uuid(b) for b in spec.books]
        if leg == "vec":
            await tuned.searcher.vector_search(ids, spec.qvec.tolist(), K, owner_id=OWNER)
        else:
            await tuned.searcher.text_search(ids, spec.qtext, K, owner_id=OWNER)
        statement, params = cap.last[leg]
        plan = await explain(statement, params, [] if leg == "kw" else settings)
        plans.append(plan)
        facts.append(plan_facts(plan))
    out = Path(st.args.out)
    (out / f"explain-{label}.txt").write_text(("\n\n" + "=" * 70 + "\n\n").join(plans))
    share: dict[str, int] = {}
    for f in facts:
        share[f["path"]] = share.get(f["path"], 0) + 1
    return {"plans": len(plans), "path_counts": share, "first": facts[0]}


# ---------------------------------------------------------------- the cases


async def sequential(searcher, specs: list[Spec]) -> list[dict]:
    calls = []
    for spec in specs:
        t = time.perf_counter()
        ids = [book_uuid(b) for b in spec.books]
        try:
            rows = await searcher.vector_search(ids, spec.qvec.tolist(), K, owner_id=OWNER)
            err = None
        except Exception as exc:
            rows, err = None, repr(exc)[:200]
        ms = (time.perf_counter() - t) * 1000
        calls.append({"vec": (rows, ms, err), "kw": (None, 0, "skipped"), "total_ms": ms})
    return calls


def seq_report(calls: list[dict]) -> dict:
    ok = [c["vec"][1] for c in calls if c["vec"][0] is not None]
    rows = [len(c["vec"][0]) for c in calls if c["vec"][0] is not None]
    rep = summarize(ok, len(calls) - len(ok))
    rep["rows_min"] = min(rows) if rows else None
    return rep


async def case_abc(st, c, searcher, cap, tuned, n_books, seconds, step) -> dict:
    """Cases A to C at a step: one combined latency run, EXPLAIN, then the forced shortcut (E)."""
    a = st.args
    out = {}
    for case in ("A", "B", "C"):
        guard(st)
        rng = random.Random(f"{a.seed}-{case}-{step}")
        n_calls = int(seconds * a.qps)
        specs = make_specs(case, n_calls, rng, c, n_books)
        warm = make_specs(case, 30, random.Random(f"warm-{case}"), c, n_books)
        await run_rate(searcher, warm, 20)  # discarded
        say(f"case {case}: {n_calls} calls at {a.qps}/s")
        calls = await run_rate(searcher, specs, a.qps)
        t = time.perf_counter()
        res = {"n_calls": n_calls, **latency_report(calls)}
        res.update(recall_report(c, specs, calls))
        res["recall_s"] = round(time.perf_counter() - t, 1)
        res["explain_vec"] = await explain_case(st, cap, tuned, specs, f"{step}-{case}-vec")
        res["explain_kw"] = await explain_case(st, cap, tuned, specs, f"{step}-{case}-kw", "kw")
        # E: the same case with the shortcut forced (sort disabled), three scan limits
        forced = {}
        e_specs = specs[: a.n_queries]
        for limit in (20_000, 100_000, 1_000_000):
            tune = ["SET LOCAL enable_sort = off", f"SET LOCAL hnsw.max_scan_tuples = {limit}"]
            forced_tuned = Tuned(searcher_sessions(searcher), tune)
            calls_e = await sequential(forced_tuned.searcher, e_specs)
            row = seq_report(calls_e)
            row.update(recall_report(c, e_specs, calls_e))
            row["explain"] = await explain_case(
                st, cap, forced_tuned, e_specs, f"{step}-{case}-E{limit}"
            )
            forced[str(limit)] = row
        res["E_forced_shortcut"] = forced
        out[case] = res
        save(st)
    return out


def searcher_sessions(searcher):
    return searcher._sessions


async def case_d(st, c, searcher, cap, tuned, step) -> dict:
    specs = make_specs("D", st.args.n_queries, random.Random(f"{st.args.seed}-D-{step}"), c, 0)
    calls = await sequential(searcher, specs)
    res = seq_report(calls)
    res.update(recall_report(c, specs, calls))
    res["explain"] = await explain_case(st, cap, tuned, specs, f"{step}-D-vec")
    return res


async def case_f(st, c, sessions, step, total) -> dict:
    """All books at once, no filter, `hnsw.ef_search` 40, 100 and 200."""
    from sqlalchemy import text

    rng = random.Random(f"{st.args.seed}-F-{step}")
    rows_idx = [rng.randrange(len(c.held_vec)) for _ in range(st.args.n_queries)]
    queries = c.held_vec[rows_idx]
    t = time.perf_counter()
    kth = kth_scores(c.vectors, [(0, total)], queries)  # only the rows loaded so far
    truth_s = round(time.perf_counter() - t, 1)
    out = {"truth_s": truth_s}
    for ef in (40, 100, 200):
        lat, rec, short = [], [], 0
        for q, kk in zip(queries, kth, strict=True):
            t = time.perf_counter()
            async with sessions() as s:
                await s.execute(text(f"SET LOCAL hnsw.ef_search = {ef}"))
                res = await s.execute(
                    text(
                        "SELECT id FROM chunks ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k"
                    ),
                    {"q": "[" + ",".join(map(str, q.tolist())) + "]", "k": K},
                )
                got = [chunk_index(r.id) for r in res]
            lat.append((time.perf_counter() - t) * 1000)
            short += len(got) < K
            rec.append(recall_from_kth(c.vectors, q, got, float(kk), n=len(c.vectors)))
        row = summarize(lat, 0)
        row.update(
            recall_mean=round(float(np.mean(rec)), 4),
            recall_min=round(float(np.min(rec)), 4),
            calls_with_too_few_rows=short,
        )
        sample = "[" + ",".join(map(str, queries[0].tolist())) + "]"
        plan = await explain(
            "SELECT id FROM chunks ORDER BY embedding <=> CAST($1 AS vector) LIMIT 30",
            (sample,),
            [f"SET LOCAL hnsw.ef_search = {ef}"],
        )
        row["explain"] = plan_facts(plan)
        (Path(st.args.out) / f"explain-{step}-F-ef{ef}.txt").write_text(plan)
        out[f"ef_{ef}"] = row
    return out


async def many_users(st, c, searcher, n_books, step) -> dict:
    out = {}
    for qps in (5, 20, 50):
        guard(st)
        specs = make_specs(
            "A",
            int(st.args.many_seconds * qps),
            random.Random(f"{st.args.seed}-U{qps}"),
            c,
            n_books,
        )
        say(f"many users: case A at {qps}/s for {st.args.many_seconds}s")
        calls = await run_rate(searcher, specs, qps)
        out[str(qps)] = latency_report(calls)
    return out


# ---------------------------------------------------------------- main


async def kw_diag(st, c, searcher, cap, n_books, step) -> dict:
    """One-off check of the keyword leg (#418): its cost with nobody else running (so it shows the
    price of one call, not queueing), and whether the nested-loop plan is the cause."""
    out: dict = {}
    for case in ("A", "B", "C"):
        specs = make_specs(case, 12, random.Random(f"diag-{case}"), c, n_books)[2:]  # 2 warm-up
        kw_ms, vec_ms = [], []
        for spec in specs:
            ids = [book_uuid(b) for b in spec.books]
            t = time.perf_counter()
            await searcher.text_search(ids, spec.qtext, K, owner_id=OWNER)
            kw_ms.append((time.perf_counter() - t) * 1000)
            t = time.perf_counter()
            await searcher.vector_search(ids, spec.qvec.tolist(), K, owner_id=OWNER)
            vec_ms.append((time.perf_counter() - t) * 1000)
        out[case] = {
            "books_per_call": len(specs[0].books),
            "kw_alone": summarize(kw_ms, 0),
            "vec_alone": summarize(vec_ms, 0),
        }
    # One book (case A queries): the app's statement as it is, then with the nested loop off.
    specs = make_specs("A", 10, random.Random("diag-plan"), c, n_books)
    variants = {
        "as_is": [],
        "no_nestloop": ["SET LOCAL enable_nestloop = off"],
        "no_nestloop_no_bitmap": [
            "SET LOCAL enable_nestloop = off",
            "SET LOCAL enable_bitmapscan = off",
        ],
    }
    plans: dict[str, list[str]] = {k: [] for k in variants}
    times: dict[str, list[float]] = {k: [] for k in variants}
    for spec in specs:
        await searcher.text_search([book_uuid(spec.books[0])], spec.qtext, K, owner_id=OWNER)
        statement, params = cap.last["kw"]
        for name, settings in variants.items():
            plan = await explain(statement, params, settings)
            plans[name].append(plan)
            m = re.search(r"Execution Time: ([\d.]+) ms", plan)
            times[name].append(float(m.group(1)) if m else float("nan"))
    for name in variants:
        out[f"plan_{name}"] = summarize(times[name], 0)
        (Path(st.args.out) / f"diag-{step}-{name}.txt").write_text(
            ("\n\n" + "=" * 70 + "\n\n").join(plans[name][:3])
        )
    return out


async def run(st: State) -> None:
    import asyncpg
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from book_rag_api.lexical import refresh_book_stats
    from book_rag_api.retrieval import SqlChunkSearcher

    a = st.args
    steps = [int(x) for x in a.steps.split(",")]
    secs = [float(x) for x in a.seconds.split(",")]
    books = layout(a.small_size, steps[-1], a.held_small)
    need = rows_needed(books)
    say(f"layout: {len(books)} books, {sum(b.size for b in books)} chunks, {need} stream rows")
    t = time.time()
    stream, texts = read_stream(need, a.cutoff)
    st.results["timings"]["download_read_s"] = round(time.time() - t, 1)
    c = build_corpus(stream, texts, books)
    del stream, texts
    save(st)

    engine = create_async_engine(
        ASYNC_DSN,
        pool_size=30,
        max_overflow=60,
        pool_pre_ping=True,
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        },
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    searcher = SqlChunkSearcher(sessions)
    cap = Capture(engine)
    tuned = Tuned(sessions, [])
    admin = await asyncpg.connect(DSN)
    st.results["pgvector_extversion"] = await admin.fetchval(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector'"
    )
    done = 0
    for si, n_small in enumerate(steps):
        guard(st)
        nb = MID_BOOKS + 1 + n_small
        new = books[done:nb]
        total = books[nb - 1].end
        step = str(total)
        res: dict = {"books": nb, "chunks": total}
        st.results["steps"][step] = res
        say(f"=== step {step}: {nb} books ===")
        for name in ("ix_chunks_embedding_hnsw", "ix_chunks_tsv", "ix_chunks_tsv_bi"):
            await admin.execute(f"DROP INDEX IF EXISTS {name}")
        res["copy_s"] = round(await copy_step(c, new), 1)
        res["copy_rows_per_s"] = round(sum(b.size for b in new) / res["copy_s"])
        save(st)
        guard(st)
        # Statistics first, while no index exists: an UPDATE of a row would otherwise add an entry
        # to every index. VACUUM FULL then drops the dead row versions, so table sizes are true.
        t = time.perf_counter()
        sem = asyncio.Semaphore(4)

        async def stats(b: Book, sem: asyncio.Semaphore = sem) -> None:
            async with sem, sessions() as s:
                await refresh_book_stats(s, book_uuid(b.index))
                await s.commit()

        await asyncio.gather(*(stats(b) for b in new))
        res["stats_s"] = round(time.perf_counter() - t, 1)
        res["vacuum_full_s"] = await timed(admin, "VACUUM FULL chunks")
        res["index_build"] = await build_indexes(admin)
        res["sizes"] = await sizes(admin)
        save(st)
        res["analyze_s"] = await timed(admin, "ANALYZE")
        res["ram"] = {"available_bytes": meminfo()["MemAvailable"], "postgres_rss": postgres_rss()}
        save(st)
        guard(st)
        if a.kw_diag:
            res["kw_diag"] = await kw_diag(st, c, searcher, cap, nb, step)
            save(st)
            done = nb
            continue
        res["cases"] = await case_abc(st, c, searcher, cap, tuned, nb, secs[si], step)
        res["D"] = await case_d(st, c, searcher, cap, tuned, step)
        save(st)
        res["F"] = await case_f(st, c, sessions, step, total)
        if si == len(steps) - 1:
            res["many_users"] = await many_users(st, c, searcher, nb, step)
        res["ram_after"] = {
            "available_bytes": meminfo()["MemAvailable"],
            "postgres_rss": postgres_rss(),
        }
        save(st)
        done = nb
    await admin.close()
    await engine.dispose()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--small-size", type=int, default=1000)
    p.add_argument("--steps", default="75,375,875", help="normal books per step")
    p.add_argument("--seconds", default="60,60,300", help="latency run length per step")
    p.add_argument("--qps", type=float, default=5)
    p.add_argument("--n-queries", type=int, default=200)
    p.add_argument("--many-seconds", type=float, default=60)
    # 20 held-back chunks per normal book: 20 distinct queries per book, so a run rarely repeats one
    # (3 gave 25-45% repeats, which would make cached latency look better than varied traffic)
    p.add_argument("--held-small", type=int, default=20, help="held-back chunks per normal book")
    p.add_argument("--cutoff", type=int, default=200, help="minimum passage length, characters")
    p.add_argument("--max-hours", type=float, default=5)
    p.add_argument("--seed", default="418")
    p.add_argument("--tag", default="run")
    p.add_argument("--out", default="results")
    p.add_argument("--pgdata", default="/tmp/pgdata")
    p.add_argument(
        "--kw-diag", action="store_true", help="load, index, test the keyword leg, skip the cases"
    )
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    args = p.parse_args()
    st = State(args, time.time(), {"args": vars(args), "timings": {}, "steps": {}})
    st.results["versions"] = {
        k: version(k) for k in ("numpy", "sqlalchemy", "asyncpg", "pgvector", "alembic", "pyarrow")
    }
    st.results["python"] = sys.version
    m = meminfo()
    st.results["machine"] = {"cores": os.cpu_count(), **cpu_info(), "mem_total": m["MemTotal"]}
    Path(args.out).mkdir(parents=True, exist_ok=True)
    try:
        if not args.no_setup:
            st.results["postgres_settings"] = setup_postgres(args)
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", ASYNC_DSN)
        command.upgrade(cfg, "head")  # env.py runs its own event loop, so not inside ours
        asyncio.run(run(st))
        st.results["finished"] = True
    except Stop as exc:
        st.results["stopped"] = str(exc)
        say("STOPPED:", exc)
    finally:
        st.results["total_s"] = round(time.time() - st.started, 1)
        save(st)


if __name__ == "__main__":
    main()

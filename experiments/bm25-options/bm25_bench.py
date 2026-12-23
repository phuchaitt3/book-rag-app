"""BM25 keyword search: four designs at about 20,000 and 200,000 chunks (#423, ADR 0012).

Measures what the ADR's pass criteria ask for, keyword search alone (no vector leg):
sequential latency in four cases, latency at a fixed request rate, whether designs 2 and 3 return
design 1's top 30, design 4's overlap with it, keyword-search disk, build times and the time to
add one 250-chunk book. `bm25_lib.evaluate` turns the numbers into verdicts (see `report.py`).

The corpus is Vietnamese Wikipedia passages (text only, no vectors), in the order of the pgvector
kernel's layout: one big book (10x a normal one), ten mid books (2x), then normal books of 375
chunks. Normal books keep their size at every step, so about 20,000 and 200,000 chunks differ in
the number of books only (`--small-size 375 --steps 23,503`). A query is the first ten words of a
held-back passage of a book in the case, as in the pgvector kernel.

Run in a Kaggle CPU kernel (see scripts/kaggle_kernels/bm25_options.toml), or against any Postgres
that has pgvector and pg_textsearch (`--no-setup --dsn ...`, for a smoke test).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any

import bm25_lib as lib
import designs
from bm25_lib import Book, K, cpu_info, layout, rows_needed, summarize

MID_BOOKS = 10  # as in the pgvector kernel's layout
# Smaller than the pgvector kernel's 100x and 2.5x, so that with 375-chunk normal books the smaller
# step still has about 20,000 chunks and at least ten normal books (ADR 0012, "Book sizes").
BIG_FACTOR = 10
MID_FACTOR = 2

DATASET = "CohereLabs/wikipedia-2023-11-embed-multilingual-v3"
REVISION = "ade45fb52bd549f5e8c065636fe4160a43c2af36"
OWNER = "bench-user"
BOOK_BASE = 2 << 100
CHUNK_BASE = 1 << 100
EXTRA_BASE = 10**6  # book index of the books added by the add-a-book test
ADD_BOOK_CHUNKS = 250
ADD_BOOK_TRIALS = 5
HERE = Path(__file__).resolve().parent
ALEMBIC_INI = HERE / "api" / "alembic.ini"
if not ALEMBIC_INI.exists():  # run from the repository, not from the Kaggle bundle
    ALEMBIC_INI = HERE.parent.parent / "apps" / "api" / "alembic.ini"
CASES = ("A", "B", "C", "D")
DSN = "postgresql://postgres@127.0.0.1:5432/bench"
ASYNC_DSN = "postgresql+asyncpg://postgres@127.0.0.1:5432/bench"


def book_uuid(i: int) -> uuid.UUID:
    return uuid.UUID(int=BOOK_BASE + i)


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
    out: dict[str, int] = {}
    path = Path("/proc/meminfo")
    if path.exists():
        for line in path.read_text().splitlines():
            k, v = line.split(":", 1)
            out[k] = int(v.split()[0]) * 1024
    return out


def postgres_rss() -> int:
    total = 0
    proc = Path("/proc")
    for pid in proc.iterdir() if proc.exists() else []:
        if pid.name.isdigit():
            try:
                if "postgres" in (pid / "comm").read_text():
                    for line in (pid / "status").read_text().splitlines():
                        if line.startswith("VmRSS"):
                            total += int(line.split()[1]) * 1024
            except OSError:
                pass
    return total


def guard(st: State) -> None:
    if time.time() - st.started > st.args.max_hours * 3600:
        raise Stop(f"time limit of {st.args.max_hours} h")
    mem = meminfo().get("MemAvailable")
    if mem is not None and mem < 2 * 2**30:
        raise Stop("under 2 GB of available RAM")
    if Path(st.args.pgdata).exists() and shutil.disk_usage(st.args.pgdata).free < 5 * 2**30:
        raise Stop("under 5 GB of free disk")


def save(st: State) -> None:
    out = Path(st.args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"results-{st.args.tag}.json").write_text(json.dumps(st.results, indent=1, default=str))


async def timed(conn: Any, sql: str, *args: Any) -> float:
    t = time.perf_counter()
    await conn.execute(sql, *args)
    return round(time.perf_counter() - t, 2)


# ---------------------------------------------------------------- Postgres and the dataset


def setup_postgres(args: argparse.Namespace) -> dict:
    """Replace the cluster apt created with one on scratch disk; return the settings used.

    pg_textsearch must be preloaded. Search settings stay at their defaults (also pg_textsearch's).
    """
    conf = {
        "shared_buffers": "8GB",
        "maintenance_work_mem": "4GB",
        "max_parallel_maintenance_workers": 3,
        "max_connections": 300,
        "shared_preload_libraries": "pg_textsearch",
        # bulk-load settings of a throw-away database
        "fsync": "off",
        "synchronous_commit": "off",
        "full_page_writes": "off",
        "wal_level": "minimal",
        "max_wal_senders": 0,
        "max_wal_size": "8GB",
        "checkpoint_timeout": "30min",
    }
    sh("pg_dropcluster --stop 17 main", check=False)
    sh(f"pg_createcluster 17 main -d {args.pgdata} -- --auth-local=trust --auth-host=trust")
    Path("/etc/postgresql/17/main/conf.d/bench.conf").write_text(
        "".join(f"{k} = '{v}'\n" for k, v in conf.items())
    )
    sh("pg_ctlcluster 17 main start")
    for _ in range(30):
        if subprocess.run("pg_isready -h 127.0.0.1", shell=True).returncode == 0:
            break
        time.sleep(1)
    sh('su postgres -c "createdb bench"')
    return {**conf, "postgres": sh("psql --version", check=False)}


def read_texts(need: int, cutoff: int, cache: str) -> list[str]:
    """The first `need` passages with at least `cutoff` characters, in dataset order."""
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
            DATASET, name, repo_type="dataset", revision=REVISION, local_dir=cache
        )

    texts: list[str] = []
    with ThreadPoolExecutor(4) as pool:
        for i in range(0, len(files), 4):
            for path in pool.map(fetch, files[i : i + 4]):
                table = pq.read_table(path, columns=["text"])
                table = table.filter(pc.greater_equal(pc.utf8_length(table["text"]), cutoff))
                texts += table["text"].to_pylist()
                os.remove(path)
            say(f"read {len(texts)} passages after {i + 4} shards")
            if len(texts) >= need:
                break
    if len(texts) < need:
        raise Stop(f"only {len(texts)} passages with at least {cutoff} characters, need {need}")
    return texts[:need]


@dataclass
class Corpus:
    books: list[Book]
    texts: list[str]  # loaded chunks, global index order
    held: dict[int, list[str]]  # held-back passages by book index: the queries come from them
    extra: list[str]  # passages for the add-a-book test


def build_corpus(stream: list[str], books: list[Book], extra_n: int) -> Corpus:
    loaded: list[str] = []
    held: dict[int, list[str]] = {}
    p = 0
    for b in books:
        loaded += stream[p : p + b.size]
        held[b.index] = stream[p + b.size : p + b.size + b.held]
        p += b.size + b.held
    return Corpus(books, loaded, held, stream[p : p + extra_n])


# ---------------------------------------------------------------- loading and structures


async def copy_step(corpus: Corpus, new: list[Book]) -> float:
    import asyncpg

    conns = [await asyncpg.connect(DSN) for _ in range(4)]
    await conns[0].copy_records_to_table(
        "books",
        columns=["id", "owner_id", "title"],
        records=[(book_uuid(b.index), OWNER, f"book {b.index}") for b in new],
    )
    queue: asyncio.Queue = asyncio.Queue()
    for b in new:
        for s in range(b.start, b.end, 5000):
            queue.put_nowait((b, s, min(b.end, s + 5000)))

    async def worker(conn: Any) -> None:
        while not queue.empty():
            b, s, e = queue.get_nowait()
            await conn.copy_records_to_table(
                "chunks",
                columns=["id", "book_id", "ordinal", "text", "page"],
                records=[
                    (chunk_id(b.index, i - b.start), book_uuid(b.index), i - b.start,
                     corpus.texts[i], i - b.start)
                    for i in range(s, e)
                ],
            )  # fmt: skip

    t = time.perf_counter()
    await asyncio.gather(*(worker(c) for c in conns))
    for c in conns:
        await c.close()
    return time.perf_counter() - t


def chunk_id(book: int, ordinal: int) -> uuid.UUID:
    return uuid.UUID(int=CHUNK_BASE + (book << 40) + ordinal)


async def drop_structures(admin: Any) -> None:
    for sql in (
        "DROP INDEX IF EXISTS ix_chunks_bm25",
        "DROP FUNCTION IF EXISTS bm25_filter(text, uuid)",
        "DROP FUNCTION IF EXISTS bm25_words(text)",
        "DROP FUNCTION IF EXISTS bm25_doc(tsvector, uuid)",
        "DROP FUNCTION IF EXISTS bm25_book(uuid)",
        "DROP TABLE IF EXISTS bm25_postings",
        "DROP INDEX IF EXISTS ix_chunks_tsv_bi",
    ):
        await admin.execute(sql)


async def build_base(admin: Any) -> dict:
    """What designs 1 and 2 read, and design 3's table. Times are seconds."""
    out = {
        "gin_tsv_bi_s": await timed(
            admin, "CREATE INDEX ix_chunks_tsv_bi ON chunks USING gin (tsv_bi)"
        )
    }
    await admin.execute(designs.POSTINGS_DDL)
    out["postings_s"] = await timed(admin, designs.POSTINGS_BUILD.format(where=""))
    return out


async def build_pgts(admin: Any) -> dict:
    *before, index, stats_off = designs.PGTS_DDL
    for sql in before:
        await admin.execute(sql)
    out = {"pgts_index_s": await timed(admin, index)}
    await admin.execute(stats_off)
    return out


async def size_mb(conn: Any, sql: str) -> float:
    return round(float(await conn.fetchval(sql)) / 1e6, 1)


async def sizes(conn: Any, with_pgts: bool) -> dict:
    out = {
        "gin_tsv_bi": await size_mb(conn, "SELECT pg_relation_size('ix_chunks_tsv_bi')"),
        "book_terms": await size_mb(conn, "SELECT pg_total_relation_size('book_terms')"),
        "tsv_bi_col": await size_mb(conn, "SELECT sum(pg_column_size(tsv_bi)) FROM chunks"),
        "postings": await size_mb(conn, "SELECT pg_total_relation_size('bm25_postings')"),
        "chunks_table": await size_mb(conn, "SELECT pg_table_size('chunks')"),
    }
    if with_pgts:
        out["pgts_index"] = await size_mb(conn, f"SELECT pg_relation_size('{designs.BM25_INDEX}')")
    return out


async def add_book(
    corpus: Corpus, sessions: Any, trial: int, *, stats: bool, postings: bool
) -> dict:
    """Add one 250-chunk book as the app would, time each part, then delete it again."""
    import asyncpg

    from book_rag_api.lexical import refresh_book_stats

    idx = EXTRA_BASE + trial
    texts = corpus.extra[trial * ADD_BOOK_CHUNKS : (trial + 1) * ADD_BOOK_CHUNKS]
    conn = await asyncpg.connect(DSN)
    out: dict[str, float] = {}
    try:
        t = time.perf_counter()
        await conn.execute(
            "INSERT INTO books (id, owner_id, title) VALUES ($1, $2, $3)",
            book_uuid(idx), OWNER, "added",
        )  # fmt: skip
        await conn.copy_records_to_table(
            "chunks",
            columns=["id", "book_id", "ordinal", "text", "page"],
            records=[(chunk_id(idx, i), book_uuid(idx), i, x, i) for i, x in enumerate(texts)],
        )
        out["insert_s"] = time.perf_counter() - t
        if stats:
            t = time.perf_counter()
            async with sessions() as s:
                await refresh_book_stats(s, book_uuid(idx))
                await s.commit()
            out["stats_s"] = time.perf_counter() - t
        if postings:
            t = time.perf_counter()
            await conn.execute(
                designs.POSTINGS_BUILD.format(where="WHERE c.book_id = $1"), book_uuid(idx)
            )
            out["postings_s"] = time.perf_counter() - t
        for sql in (
            "DELETE FROM bm25_postings WHERE book_id = $1",
            "DELETE FROM book_terms WHERE book_id = $1",
            "DELETE FROM chunks WHERE book_id = $1",
            "DELETE FROM books WHERE id = $1",
        ):
            await conn.execute(sql, book_uuid(idx))
    finally:
        await conn.close()
    return out


def med(trials: list[dict], key: str) -> float:
    return round(statistics.median(t.get(key, 0.0) for t in trials), 3)


# ---------------------------------------------------------------- the four searches


@dataclass
class Hit:
    id: uuid.UUID
    book_id: uuid.UUID
    score: float | None = None


def params_one_book(book: uuid.UUID, query: str, limit: int) -> dict:
    return {
        "book_id": book,
        "owner_id": OWNER,
        "query": query,
        "share": designs.RARE_SHARE,
        "k1": designs.K1,
        "b": designs.B,
        "limit": limit,
    }


def params_many_books(books: list[uuid.UUID], query: str, limit: int) -> dict:
    return {
        "book_ids": books,
        "owner_id": OWNER,
        "query": query,
        "share": designs.RARE_SHARE,
        "k1": designs.K1,
        "b": designs.B,
        "limit": limit,
    }


class Searches:
    """The four designs behind one call each: `search(design, book_ids, query, limit)`."""

    def __init__(self, sessions: Any) -> None:
        from book_rag_api.retrieval import SqlChunkSearcher

        self.sessions = sessions
        self.app = SqlChunkSearcher(sessions)

    async def _rows(self, stmt: Any, params: dict) -> list[Any]:
        async with self.sessions() as s:
            return list((await s.execute(stmt, params)).all())

    async def d1_per_book(self, book: uuid.UUID, query: str, limit: int) -> list[Hit]:
        rows = await self._rows(designs.BM25_SEARCH, params_one_book(book, query, limit))
        return [Hit(r.id, book) for r in rows]

    async def d2_per_book(self, book: uuid.UUID, query: str, limit: int) -> list[Hit]:
        rows = await self._rows(designs.FIXED_SEARCH, params_one_book(book, query, limit))
        return [Hit(r.id, book, r.score) for r in rows]

    async def d3_per_book(self, books: list[uuid.UUID], query: str, limit: int) -> list[list[Hit]]:
        rows = await self._rows(designs.WORDLIST_SEARCH, params_many_books(books, query, limit))
        by_book: dict[uuid.UUID, list[Hit]] = {b: [] for b in books}
        for r in rows:  # ordered by book, then rank
            by_book[r.book_id].append(Hit(r.id, r.book_id, r.score))
        return [by_book[b] for b in books]

    async def d4_all(self, books: list[uuid.UUID], query: str, limit: int) -> list[Hit]:
        params = {"book_ids": books, "owner_id": OWNER, "query": query, "limit": limit}
        rows = await self._rows(designs.pgts_search(len(books)), params)
        return [Hit(r.id, r.book_id, r.score) for r in rows]

    async def search(
        self, design: str, books: list[uuid.UUID], query: str, limit: int
    ) -> list[Hit]:
        """What the app would return for these books: one list of at most `limit` hits."""
        from book_rag_api.retrieval import or_query

        if design == "d1":  # the app's own path, with its statistics check
            got = await self.app.text_search(books, query, limit, owner_id=OWNER)
            return [Hit(c.id, c.book_id) for c in got]
        if design == "d4":
            return await self.d4_all(books, query, limit) if or_query(query) else []
        if not or_query(query):
            return []
        if design == "d2":
            per = [await self.d2_per_book(b, query, limit) for b in books]
        else:
            per = await self.d3_per_book(books, query, limit)
        return per[0] if len(per) == 1 else lib.interleave(per, limit)


# ---------------------------------------------------------------- queries and measuring


@dataclass
class Spec:
    case: str
    books: list[int]
    qtext: str


def first_words(text: str, n: int = 10) -> str:
    return " ".join(text.split()[:n])


def make_specs(case: str, n: int, rng: random.Random, c: Corpus, n_books: int) -> list[Spec]:
    """`n` queries for case A (one normal book), B (ten normal), C (ten mid), D (the big book);
    case M mixes the four evenly, for the fixed-rate run."""
    small = [b.index for b in c.books[:n_books] if b.kind == "small"]
    mid = [b.index for b in c.books if b.kind == "mid"]
    specs = []
    for _ in range(n):
        kind = rng.choice(CASES) if case == "M" else case
        if kind == "A":
            books = [rng.choice(small)]
        elif kind == "B":
            books = rng.sample(small, min(10, len(small)))
        elif kind == "C":
            books = list(mid)
        else:
            books = [0]
        src = rng.choice(books)
        specs.append(Spec(kind, books, first_words(rng.choice(c.held[src]))))
    return specs


def ids_of(spec: Spec) -> list[uuid.UUID]:
    return [book_uuid(b) for b in spec.books]


async def sequential(searches: Searches, design: str, specs: list[Spec], cap_s: float) -> dict:
    """One search at a time, nothing else running; stops after `cap_s` seconds."""
    ms: list[float] = []
    errors, first_error, rows = 0, None, []
    start = time.perf_counter()
    for spec in specs:
        if time.perf_counter() - start > cap_s:
            break
        t = time.perf_counter()
        try:
            got = await searches.search(design, ids_of(spec), spec.qtext, K)
            rows.append(len(got))
        except Exception as exc:
            errors += 1
            first_error = first_error or repr(exc)[:300]
            continue
        ms.append((time.perf_counter() - t) * 1000)
    res = summarize(ms, errors)
    if first_error:
        res["first_error"] = first_error
    res["rows_mean"] = round(sum(rows) / len(rows), 1) if rows else None
    res["capped"] = len(ms) + errors < len(specs)
    return res


async def at_rate(searches: Searches, design: str, specs: list[Spec], qps: float) -> dict:
    """Start `specs` at `qps` without waiting for answers; latency overall and per case."""
    ms: list[float] = []
    errors: list[str] = []
    by_case: dict[str, list[float]] = {s.case: [] for s in specs}
    case_errors = dict.fromkeys(by_case, 0)

    async def one(spec: Spec) -> None:
        t = time.perf_counter()
        try:
            await asyncio.wait_for(searches.search(design, ids_of(spec), spec.qtext, K), 60)
        except Exception as exc:
            errors.append(repr(exc)[:300])
            case_errors[spec.case] += 1
            return
        took = (time.perf_counter() - t) * 1000
        ms.append(took)
        by_case[spec.case].append(took)

    tasks, start = [], time.perf_counter()
    for i, spec in enumerate(specs):
        wait = i / qps - (time.perf_counter() - start)
        if wait > 0:
            await asyncio.sleep(wait)
        tasks.append(asyncio.create_task(one(spec)))
    await asyncio.gather(*tasks)
    res = summarize(ms, len(errors))
    res["cases"] = {c: summarize(v, case_errors[c]) for c, v in sorted(by_case.items())}
    if errors:
        res["first_error"] = errors[0]
    return res


async def quality(searches: Searches, specs: list[Spec], cap_s: float) -> dict:
    """Against today's query, book by book: designs 2 and 3 must return the same top 30 (equal
    scores may swap); design 4's top 30 is compared by overlap with the app's merged list."""
    queries, mism = 0, {"d2": 0, "d3": 0}
    overlaps: list[float] = []
    first: dict[str, str] = {}
    start = time.perf_counter()
    for spec in specs:
        if time.perf_counter() - start > cap_s:
            break
        ids = ids_of(spec)
        ref = [await searches.d1_per_book(b, spec.qtext, K) for b in ids]
        d2 = [await searches.d2_per_book(b, spec.qtext, 2 * K) for b in ids]
        d3 = await searches.d3_per_book(ids, spec.qtext, 2 * K)
        for name, got in (("d2", d2), ("d3", d3)):
            for r, g in zip(ref, got, strict=True):
                if not lib.same_top([h.id for h in r], [(h.id, h.score or 0.0) for h in g]):
                    mism[name] += 1
                    first.setdefault(name, f"case {spec.case}: {spec.qtext!r}")
                    break
        merged = lib.interleave(ref, K)
        d4 = await searches.d4_all(ids, spec.qtext, K)
        overlaps.append(lib.top_overlap([h.id for h in merged], [h.id for h in d4]))
        queries += 1
    return {
        "d2": {"queries": queries, "mismatches": mism["d2"], "first": first.get("d2")},
        "d3": {"queries": queries, "mismatches": mism["d3"], "first": first.get("d3")},
        "overlap": {
            "d4": {
                "queries": queries,
                "mean": round(statistics.fmean(overlaps), 4) if overlaps else None,
                "min": round(min(overlaps), 4) if overlaps else None,
            }
        },
    }


async def explain_all(st: State, sessions: Any, c: Corpus, n_books: int, step: str) -> None:
    """EXPLAIN (ANALYZE, BUFFERS) of every design's statement for 3 queries of each case."""
    from sqlalchemy import text

    out = Path(st.args.out)
    for case in CASES:
        specs = make_specs(case, 3, random.Random(f"explain-{case}"), c, n_books)
        plans: dict[str, list[str]] = {d: [] for d in lib.DESIGNS}
        async with sessions() as s:
            for spec in specs:
                ids = ids_of(spec)
                jobs = {
                    "d1": (designs.BM25_SEARCH, params_one_book(ids[0], spec.qtext, K)),
                    "d2": (designs.FIXED_SEARCH, params_one_book(ids[0], spec.qtext, K)),
                    "d3": (designs.WORDLIST_SEARCH, params_many_books(ids, spec.qtext, K)),
                    "d4": (
                        designs.pgts_search(len(ids)),
                        {"book_ids": ids, "owner_id": OWNER, "query": spec.qtext, "limit": K},
                    ),
                }
                for d, (stmt, params) in jobs.items():
                    rows = await s.execute(text("EXPLAIN (ANALYZE, BUFFERS) " + stmt.text), params)
                    plans[d].append("\n".join(r[0] for r in rows))
        for d, p in plans.items():
            (out / f"explain-{step}-{case}-{d}.txt").write_text(
                ("\n\n" + "=" * 70 + "\n\n").join(p), encoding="utf-8"
            )


# ---------------------------------------------------------------- the run


async def run(st: State) -> None:
    import asyncpg
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from book_rag_api.lexical import refresh_book_stats

    a = st.args
    steps = [int(x) for x in a.steps.split(",")]
    books = layout(a.small_size, steps[-1], a.held_small, BIG_FACTOR, MID_FACTOR)
    extra_n = ADD_BOOK_CHUNKS * ADD_BOOK_TRIALS
    need = rows_needed(books) + extra_n
    say(f"layout: {len(books)} books, {sum(b.size for b in books)} chunks, {need} passages")
    t = time.time()
    stream = read_texts(need, a.cutoff, a.hf_dir)
    st.results["timings"]["download_read_s"] = round(time.time() - t, 1)
    c = build_corpus(stream, books, extra_n)
    del stream
    save(st)

    engine = create_async_engine(
        ASYNC_DSN,
        pool_size=30,
        max_overflow=60,
        pool_pre_ping=True,
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
            "server_settings": {
                "statement_timeout": str(int(a.statement_timeout_s * 1000)),
                **designs.PGTS_SETTINGS,  # designs 1 to 3 name 'simple' in every call
            },
        },
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    searches = Searches(sessions)
    admin = await asyncpg.connect(DSN)
    ext = await admin.fetchrow(
        "SELECT default_version FROM pg_available_extensions WHERE name = $1", "pg_textsearch"
    )
    st.results["pg_textsearch_version"] = ext[0] if ext else None
    done = 0
    for n_small in steps:
        guard(st)
        nb = 1 + MID_BOOKS + n_small
        new = books[done:nb]
        total = books[nb - 1].end
        step = str(total)
        res: dict = {"books": nb, "chunks": total}
        st.results["steps"][step] = res
        say(f"=== step {step}: {nb} books ===")
        await drop_structures(admin)
        res["copy_s"] = round(await copy_step(c, new), 1)
        t = time.perf_counter()
        sem = asyncio.Semaphore(4)

        async def stats(b: Book, sem: asyncio.Semaphore = sem) -> None:
            async with sem, sessions() as s:
                await refresh_book_stats(s, book_uuid(b.index))
                await s.commit()

        await asyncio.gather(*(stats(b) for b in new))
        res["stats_s"] = round(time.perf_counter() - t, 1)
        res["vacuum_full_s"] = await timed(admin, "VACUUM FULL chunks")
        res["build"] = await build_base(admin)
        res["analyze_s"] = await timed(admin, "ANALYZE")
        res["sizes"] = await sizes(admin, with_pgts=False)
        save(st)
        guard(st)

        # Adding a book: designs 1 to 3, before design 4's index exists.
        trials = [
            await add_book(c, sessions, i, stats=True, postings=True)
            for i in range(ADD_BOOK_TRIALS)
        ]
        base_add = med(trials, "insert_s") + med(trials, "stats_s")
        res["add_book"] = {
            "insert_s": med(trials, "insert_s"),
            "stats_s": med(trials, "stats_s"),
            "postings_s": med(trials, "postings_s"),
        }
        add_s = {"d1": base_add, "d2": base_add, "d3": base_add + med(trials, "postings_s")}

        res["build"].update(await build_pgts(admin))
        res["analyze2_s"] = await timed(admin, "ANALYZE")
        res["sizes"] = await sizes(admin, with_pgts=True)
        trials4 = [
            await add_book(c, sessions, i, stats=False, postings=False)
            for i in range(ADD_BOOK_TRIALS)
        ]
        res["add_book"]["insert_with_pgts_s"] = med(trials4, "insert_s")
        add_s["d4"] = med(trials4, "insert_s")
        res["add_book_s"] = {d: round(v, 3) for d, v in add_s.items()}
        res["kw_disk_mb"] = {d: round(lib.keyword_disk_mb(res["sizes"], d), 1) for d in lib.DESIGNS}
        res["ram"] = {
            "available_bytes": meminfo().get("MemAvailable"),
            "postgres_rss": postgres_rss(),
        }
        save(st)
        guard(st)

        # Sequential latency, designs in turn over the same queries, after a discarded warm-up.
        res["cases"] = {}
        for case in CASES:
            specs = make_specs(case, a.n_queries, random.Random(f"{a.seed}-{case}-{step}"), c, nb)
            warm = make_specs(case, 3, random.Random(f"warm-{case}"), c, nb)
            res["cases"][case] = {}
            for d in lib.DESIGNS:
                guard(st)
                await sequential(searches, d, warm, a.cap_seconds)
                say(f"case {case} {d}: up to {len(specs)} searches")
                res["cases"][case][d] = await sequential(searches, d, specs, a.cap_seconds)
                save(st)
        # Fixed request rate, a mix of the four cases.
        res["rate"] = {}
        for d in lib.DESIGNS:
            guard(st)
            specs = make_specs(
                "M", int(a.rate_seconds * a.qps), random.Random(f"{a.seed}-M-{step}"), c, nb
            )
            say(f"rate {d}: {len(specs)} searches at {a.qps}/s")
            res["rate"][d] = await at_rate(searches, d, specs, a.qps)
            save(st)
        # Same top 30 as today's query, and design 4's overlap.
        res["quality"] = {}
        per_case = max(1, a.n_quality // len(CASES))
        merged: dict[str, Any] = {"d2": [], "d3": [], "overlap": []}
        for case in CASES:
            guard(st)
            specs = make_specs(case, per_case, random.Random(f"{a.seed}-Q-{case}-{step}"), c, nb)
            res["quality"][case] = q = await quality(searches, specs, a.cap_seconds)
            merged["d2"].append(q["d2"])
            merged["d3"].append(q["d3"])
            merged["overlap"].append(q["overlap"]["d4"])
        res["equiv"] = {
            d: {
                "queries": sum(x["queries"] for x in merged[d]),
                "mismatches": sum(x["mismatches"] for x in merged[d]),
            }
            for d in ("d2", "d3")
        }
        weights = [x["queries"] for x in merged["overlap"]]
        means = [x["mean"] for x in merged["overlap"] if x["mean"] is not None]
        res["overlap"] = {
            "d4": {
                "queries": sum(weights),
                "mean": round(
                    sum(m * w for m, w in zip(means, weights, strict=False)) / max(1, sum(weights)),
                    4,
                )
                if means
                else None,
            }
        }
        save(st)
        if a.explain:
            await explain_all(st, sessions, c, nb, step)
        res["ram_after"] = {
            "available_bytes": meminfo().get("MemAvailable"),
            "postgres_rss": postgres_rss(),
        }
        save(st)
        done = nb
    await admin.close()
    await engine.dispose()


def main() -> None:
    global ASYNC_DSN, DSN
    p = argparse.ArgumentParser()
    p.add_argument("--small-size", type=int, default=375, help="chunks of a normal book")
    p.add_argument("--steps", default="23,503", help="normal books per step (20k, 200k chunks)")
    p.add_argument("--n-queries", type=int, default=100, help="sequential searches per case")
    p.add_argument("--cap-seconds", type=float, default=120, help="time cap of one measurement")
    p.add_argument("--qps", type=float, default=5)
    p.add_argument("--rate-seconds", type=float, default=60)
    p.add_argument("--n-quality", type=int, default=80, help="queries of the top-30 comparison")
    p.add_argument("--held-small", type=int, default=20, help="held-back passages per normal book")
    p.add_argument("--cutoff", type=int, default=200, help="minimum passage length, characters")
    p.add_argument("--statement-timeout-s", type=float, default=120)
    p.add_argument("--max-hours", type=float, default=5)
    p.add_argument("--seed", default="423")
    p.add_argument("--tag", default="run")
    p.add_argument("--out", default="results")
    p.add_argument("--pgdata", default="/tmp/pgdata")
    p.add_argument("--hf-dir", default=str(Path(tempfile.gettempdir()) / "hf"))
    p.add_argument("--explain", action="store_true", help="save EXPLAIN plans of each design")
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    p.add_argument("--dsn", help="postgresql://user:password@host:port/db (with --no-setup)")
    args = p.parse_args()
    if args.dsn:
        DSN = args.dsn
        ASYNC_DSN = args.dsn.replace("postgresql://", "postgresql+asyncpg://", 1)
    st = State(args, time.time(), {"args": vars(args), "timings": {}, "steps": {}})
    st.results["versions"] = {k: version(k) for k in ("sqlalchemy", "asyncpg", "alembic")}
    st.results["python"] = sys.version
    st.results["machine"] = {
        "cores": os.cpu_count(),
        **cpu_info(),
        "mem_total": meminfo().get("MemTotal"),
    }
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
        steps = list(st.results["steps"])
        if st.results.get("finished") and len(steps) == 2:
            verdicts = lib.evaluate(st.results, steps[0], steps[1])
            st.results["verdicts"] = verdicts
            st.results["winner"] = lib.winner(verdicts, st.results, steps[1])
            save(st)


if __name__ == "__main__":
    main()

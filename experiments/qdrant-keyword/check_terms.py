r"""Check 2 and 4 of #618: does Qdrant's BM25 rank the app's own words and word pairs as today?

Postgres makes the search terms with the app's functions (migrations 0007 and 0009) and ranks with
pg_textsearch. Qdrant gets the same prepared text and splits it at spaces only. A plain BM25
written out here is the second reference. Text: data/vsl.pdf, a history of Vietnam with many
hyphenated names.

  uv run --no-project --with "psycopg[binary],pypdfium2" \
    python check_terms.py REPO PG_DSN OUT URL...
"""

import json
import math
import random
import re
import sys
import unicodedata
import urllib.error
import urllib.request
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pypdfium2

LIMIT = 30
K1, B = 1.2, 0.75
VERSIONS = Path("apps/api/migrations/versions")


def call(url: str, method: str, path: str, body: object = None) -> dict:
    request = urllib.request.Request(
        url + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as answer:
            return json.load(answer)
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"{method} {path}: {error.read().decode()[:400]}") from None


def functions(repo: Path) -> list[str]:
    """The SQL functions as the migrations write them, without importing Alembic."""
    found = []
    for name in ("0007_syllable_bigrams.py", "0009_pg_textsearch.py"):
        source = (repo / VERSIONS / name).read_text(encoding="utf-8")
        found += re.findall(r'"""\n(CREATE FUNCTION .*?)"""', source, re.S)
    return found


def passages(repo: Path) -> list[str]:
    # pypdfium2 is what the app reads with.
    pdf = pypdfium2.PdfDocument(repo / "data/vsl.pdf")
    text = "\n".join(page.get_textpage().get_text_range() for page in pdf)
    text = unicodedata.normalize("NFC", text.replace("\0", " "))
    words = text.split()
    return [" ".join(words[i : i + 170]) for i in range(0, len(words) - 170, 170)]


ODD = [
    "ĐẠI HỌC Quốc gia Hà Nội, Đà Nẵng; Nguyễn Thị Ánh đã đến.",
    unicodedata.normalize("NFD", "Ngôn ngữ ký hiệu của người điếc Việt Nam"),
    "e-mail: ten@example.com, https://example.com/a?b=1"
    " snake_case 3,14 -5 2.0 C++ d'Alembert O'Neil",
    "từ\u00a0có khoảng trắng cứng \u200bvà zero\u200bwidth, dấu … “ngoặc” — gạch",
    "một từ rất dài " + "đ" * 900 + " hết",
]


def bm25(
    docs: list[Counter], query: list[str], among: set[int], corpus: set[int]
) -> dict[int, float]:
    n = len(corpus)
    avg = sum(sum(docs[i].values()) for i in corpus) / n
    scores: dict[int, float] = {}
    for word in query:
        df = sum(1 for i in corpus if word in docs[i])
        idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
        for i in among:
            tf = docs[i][word]
            if tf:
                size = sum(docs[i].values())
                part = tf * (K1 + 1) / (tf + K1 * (1 - B + B * size / avg))
                scores[i] = scores.get(i, 0.0) + idf * part
    return scores


def agrees(got: list[tuple[int, float]], truth: dict[int, float]) -> bool:
    """The same best scores in the same order. Equal scores may swap."""
    want = sorted(truth.values(), reverse=True)[:LIMIT]
    return len(got) == len(want) and all(
        math.isclose(truth.get(i, -1.0), w, rel_tol=1e-3)
        for (i, _), w in zip(got, want, strict=True)
    )


def main(repo: Path, dsn: str, out: Path, urls: list[str]) -> None:
    rng = random.Random(618)
    texts = passages(repo) + ODD
    # Ten books of very different sizes, so that statistics per book differ from those of all.
    books = [uuid.UUID(int=k + 1) for k in range(10)]
    book_of = [books[min(9, int(10 * (i / len(texts)) ** 2))] for i in range(len(texts))]
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute("DROP TABLE IF EXISTS chunks")
        for sql in functions(repo):
            name = re.search(r"FUNCTION (\w+)\(", sql)
            assert name
            db.execute(f"DROP FUNCTION IF EXISTS {name[1]} CASCADE")
        db.execute("CREATE EXTENSION IF NOT EXISTS pg_textsearch")
        for sql in functions(repo):
            db.execute(sql)
        db.execute(
            "CREATE TABLE chunks (id int PRIMARY KEY, book_id uuid, text text, tsv_bi tsvector"
            " GENERATED ALWAYS AS (to_tsvector('simple', text) || bigram_tsvector(text)) STORED)"
        )
        with db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO chunks VALUES (%s, %s, %s)",
                list(zip(range(len(texts)), book_of, texts, strict=True)),
            )
        db.execute(
            "CREATE INDEX ix_chunks_bm25 ON chunks USING bm25 (bm25_doc(tsv_bi, book_id))"
            " WITH (text_config='simple', k1=1.2, b=0.75)"
        )
        db.execute("SELECT set_config('default_text_search_config', 'pg_catalog.simple', false)")
        # Without the marker word of the book, which only pg_textsearch needs.
        rows = db.execute(
            "SELECT substr(d, length(bm25_book(book_id)) + 2) FROM"
            " (SELECT id, book_id, bm25_doc(tsv_bi, book_id) AS d FROM chunks) s ORDER BY id"
        ).fetchall()
        prepared = [r[0] for r in rows]
        asked = []
        for _ in range(200):
            words = rng.choice(texts).split()
            start = rng.randrange(max(1, len(words) - 12))
            asked.append(" ".join(words[start : start + 12]))
        asked += [t[:200] for t in ODD]
        queries = [db.execute("SELECT bm25_words(%s)", [q]).fetchone()[0] for q in asked]
        current = [
            [
                r[0]
                for r in db.execute(
                    "SELECT id FROM (SELECT id, bm25_doc(tsv_bi, book_id) <@>"
                    " to_bm25query(bm25_words(%s), 'ix_chunks_bm25') AS d FROM chunks"
                    " ORDER BY bm25_doc(tsv_bi, book_id) <@>"
                    " to_bm25query(bm25_words(%s), 'ix_chunks_bm25') LIMIT 30) s"
                    " WHERE d < 0 ORDER BY d",
                    [q, q],
                )
            ]
            for q in asked
        ]
        # What pg_textsearch really counts: it parses the prepared text once more, which splits
        # 'giao-châu' again and counts 'giao' and 'châu' twice.
        reparse = (
            "SELECT array(SELECT lexeme FROM unnest(to_tsvector('simple', {0})) l,"
            " generate_series(1, cardinality(l.positions)))"
        )
        again = [
            Counter(r[0])
            for r in db.execute(
                reparse.format("bm25_doc(tsv_bi, book_id)") + " FROM chunks ORDER BY id"
            )
        ]
        again_queries = [db.execute(reparse.format("%s"), [q]).fetchone()[0] for q in queries]
    docs = [Counter(p.split(" ")) for p in prepared]
    everything = set(range(len(docs)))
    chosen = [rng.sample(books, 3) for _ in queries]

    second = []
    for words, now in zip(again_queries, current, strict=True):
        scores = bm25(again, words, everything, everything)
        best = sorted(scores, key=lambda i: -scores[i])[:LIMIT]
        second.append(len(set(best) & set(now)) / max(1, len(now)))
    result: dict = {
        "chunks": len(docs),
        "queries": len(queries),
        "plain_bm25_on_words_split_twice_overlap_with_pg_textsearch": round(
            sum(second) / len(second), 4
        ),
        "servers": {},
    }
    for url in urls:
        version = call(url, "GET", "/")["version"]
        call(url, "DELETE", "/collections/terms")
        call(url, "PUT", "/collections/terms", {"vectors": {}})
        call(
            url,
            "PUT",
            "/collections/terms/index?wait=true",
            {"field_name": "book_id", "field_schema": {"type": "keyword", "is_tenant": True}},
        )
        call(
            url,
            "PUT",
            "/collections/terms/index?wait=true",
            {
                "field_name": "terms",
                "field_schema": {
                    "type": "text",
                    "tokenizer": "whitespace",
                    "lowercase": False,
                    "scoring": {"type": "bm25", "k": K1, "b": B},
                },
            },
        )
        points = [
            {"id": i, "vector": {}, "payload": {"book_id": str(book_of[i]), "terms": p}}
            for i, p in enumerate(prepared)
        ]
        for start in range(0, len(points), 100):
            call(
                url,
                "PUT",
                "/collections/terms/points?wait=true",
                {"points": points[start : start + 100]},
            )

        # Every distinct term must be found in exactly the chunks that hold it.
        vocabulary = sorted(set().union(*docs))
        sample = rng.sample(vocabulary, 1500)
        sample += sorted({w for d in docs[-len(ODD) :] for w in d})

        def found_wrongly(word: str, url: str = url) -> bool:
            found = call(
                url,
                "POST",
                "/collections/terms/points/query",
                {"query": {"text": word}, "using": "terms", "limit": len(docs)},
            )["result"]["points"]
            return {p["id"] for p in found} != {i for i, d in enumerate(docs) if word in d}

        with ThreadPoolExecutor(8) as pool:
            bad = list(pool.map(found_wrongly, sample))
        wrong = [w[:80] for w, b in zip(sample, bad, strict=True) if b]

        def search(
            query: str, picked: list | None, idf: bool, url: str = url
        ) -> list[tuple[int, float]]:
            scope = [{"key": "book_id", "match": {"any": [str(b) for b in picked or []]}}]
            body: dict = {"query": {"text": query}, "using": "terms", "limit": LIMIT}
            if picked:
                body["filter"] = {"must": scope}
            if idf:
                body["params"] = {"idf": {"corpus": {"must": scope}}}
            answer = call(url, "POST", "/collections/terms/points/query", body)
            return [(p["id"], p["score"]) for p in answer["result"]["points"]]

        same = {"all_books": 0, "three_books_global_statistics": 0, "three_books_own_statistics": 0}
        top30_as_postgres = 0
        overlap = []
        for q, picked, now in zip(queries, chosen, current, strict=True):
            words = q.split(" ")
            inside = {i for i in everything if book_of[i] in picked}
            got = search(q, None, False)
            truth = bm25(docs, words, everything, everything)
            same["all_books"] += agrees(got, truth)
            same["three_books_global_statistics"] += agrees(
                search(q, picked, False), bm25(docs, words, inside, everything)
            )
            same["three_books_own_statistics"] += agrees(
                search(q, picked, True), bm25(docs, words, inside, inside)
            )
            ids = {i for i, _ in got}
            top30_as_postgres += ids == set(now)
            overlap.append(len(ids & set(now)) / max(1, len(now)))
        result["servers"][version] = {
            "terms_checked": len(sample),
            "terms_found_wrongly": wrong,
            "same_ranking_as_plain_bm25": same,
            "same_30_as_pg_textsearch": top30_as_postgres,
            "mean_overlap_with_pg_textsearch": round(sum(overlap) / len(overlap), 4),
        }
    out.write_text(json.dumps(result, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=1, ensure_ascii=True))


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4:])

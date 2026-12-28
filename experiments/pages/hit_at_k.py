"""Hit@5 and Hit@1 on the 40 page questions: ground-truth text against Tesseract text (#340).

PROVISIONAL (#271, #288). The metric, settings and target rule are fixed in
docs/benchmarks/page-readers.md, "Retrieval on the 40 questions", before the first run.

The ranking is experiments/book-testset/bench.py, run unchanged; this script only writes its
input files for one text source, reads each question's ranking from it and scores them.

  python experiments/pages/hit_at_k.py run truth <pages_dir> <work_dir>
  python experiments/pages/hit_at_k.py run tesseract <pages_dir> <work_dir>
  python experiments/pages/hit_at_k.py score <work_dir> <out_json>

#273 adds a third source, a vision model's text:

  python experiments/pages/hit_at_k.py run vlm <pages_dir> <work_dir> <outputs.jsonl>
  python experiments/pages/hit_at_k.py score <work_dir> <out_json> vlm

`score ... vlm` writes `vlm` minus ground truth where the plain form writes Tesseract's, with the
same target rule, and needs only the `truth` and `vlm` runs.

`run` needs the packages of bench.py (see its docstring) and, for speed, a GPU. `work_dir`
holds page text, so keep it outside the repository.
"""

from __future__ import annotations

import json
import os
import platform
import random
import re
import runpy
import sys
import unicodedata
from pathlib import Path
from typing import Any

from book_rag.chunking import chunk_book
from book_rag.parsing import PageText, ParsedBook, Section

HERE = Path(__file__).parent
BENCH = HERE.parent / "book-testset" / "bench.py"
TESSERACT = HERE / "results" / "tesseract-vie-eng-UNCHECKED.json"
SOURCES = ("truth", "tesseract", "vlm")
ARMS = {
    "4_bge_m3_bm25_rrf": "hybrid (app default, primary)",
    "5_rrf_plus_bge_reranker_top20": "hybrid + reranker",
    "3_bge_m3_chunks": "bge-m3 only",
    "bm25_only": "BM25 only",
}
PRIMARY = "4_bge_m3_bm25_rrf"
MARGIN = 0.10
SEED = 273
RESAMPLES = 10_000


def norm(text: str) -> str:
    """The normalisation reader_cer.py applies, used for both text sources."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def page_texts(source: str, pages_dir: Path, outputs: Path | None = None) -> dict[str, str]:
    ids = [m["id"] for m in jsonl(pages_dir / "manifest.jsonl")]
    if source == "truth":
        return {i: norm((pages_dir / "text" / f"{i}.txt").read_text(encoding="utf-8")) for i in ids}
    if outputs:  # the model read all 50 pages, so its index is its own text, like Tesseract's
        read = {r["id"]: norm(r.get("text", "")) for r in jsonl(outputs)}
        return {i: read[i] for i in ids}
    rows = json.loads(TESSERACT.read_text(encoding="utf-8"))["pages"]
    hyp = {r["id"]: norm(r["hyp"]) for r in rows}
    return {i: hyp[i] for i in ids}


def write_inputs(source: str, pages_dir: Path, out: Path, outputs: Path | None = None) -> None:
    """chunks.jsonl and questions.jsonl in bench.py's format.

    Each page is its own section, so no chunk crosses a page: the sampled pages are not
    consecutive in their books. All 50 pages (held-out and dev) are one index.
    """
    chunks: list[dict[str, Any]] = []
    of_page: dict[str, list[int]] = {}
    for page_id, text in sorted(page_texts(source, pages_dir, outputs).items()):
        section = Section(page_id, page_id, 1, (PageText(1, text),))
        book = ParsedBook(page_id, 1, (section,))
        for chunk in chunk_book(book):
            of_page.setdefault(page_id, []).append(len(chunks))
            chunks.append({"page_id": page_id, "text": chunk.text})
    questions = [
        {
            "id": q["page_id"],
            "source_id": q["page_id"],
            "kind": "seen",  # written by reading the page's ground-truth text
            "closed_book_correct": False,  # not tested
            "question": q["question"],
            "generator": "agent-drafted (#271)",
            # A page the reader failed on has no chunk: its question can never hit. bench.py
            # reads source_chunk only for its word-overlap diagnostic.
            "source_chunk": of_page.get(q["page_id"], [0])[0],
            "gold_chunks": of_page.get(q["page_id"], []),  # a hit is any chunk of the right page
        }
        for q in jsonl(HERE / "questions.jsonl")
    ]
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in (("chunks.jsonl", chunks), ("questions.jsonl", questions)):
        (out / name).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )


def run(source: str, pages_dir: Path, work: Path, outputs: Path | None = None) -> None:
    out = work / source
    write_inputs(source, pages_dir, out, outputs)
    os.environ.update(
        OUT_DIR=str(out),
        QUESTIONS=str(out / "questions.jsonl"),
        RESULTS=str(out / "bench.json"),
        WEIGHTS="",
    )
    bench = runpy.run_path(str(BENCH))
    questions = {q["id"]: q for q in bench["questions"]}
    ranks: dict[str, dict[str, int]] = {}
    for arm in ARMS:
        if arm not in bench["ranked"]:
            continue
        for qid, ranking in bench["ranked"][arm].items():
            gold = set(questions[qid]["gold_chunks"])
            ranks.setdefault(arm, {})[qid] = next(
                (n for n, c in enumerate(ranking, start=1) if c in gold), 0
            )
    payload = {
        "source": source,
        "n_chunks": len(bench["passages"]),
        "hardware": bench["results"]["hardware"],
        "python": platform.python_version(),
        "ranks": ranks,
    }
    (out / "ranks.json").write_text(json.dumps(payload, indent=1), encoding="utf-8")


def interval(values: dict[str, float], by_book: bool) -> list[float]:
    """95% percentile bootstrap of the mean, resampling books (page id prefix) or questions."""
    groups: dict[str, list[float]] = {}
    for qid, value in sorted(values.items()):
        groups.setdefault(qid[:3] if by_book else qid, []).append(value)
    units = list(groups.values())
    rng = random.Random(SEED)
    means = []
    for _ in range(RESAMPLES):
        drawn = [v for unit in rng.choices(units, k=len(units)) for v in unit]
        means.append(sum(drawn) / len(drawn))
    means.sort()
    return [round(means[int(0.025 * RESAMPLES)], 4), round(means[int(0.975 * RESAMPLES)], 4)]


def stat(values: dict[str, float]) -> dict[str, Any]:
    return {
        "mean": round(sum(values.values()) / len(values), 4),
        "ci95_books": interval(values, by_book=True),
        "ci95_questions": interval(values, by_book=False),
    }


def verdict(difference: float, lower: float) -> str:
    """The target rule: a reader's Hit@5 within MARGIN of the ground-truth ceiling."""
    if difference < -MARGIN - 1e-9:
        return "fail"
    return "pass" if lower >= -MARGIN - 1e-9 else "pass, interval reaches past the margin"


def score(work: Path, out_json: Path, other: str = "tesseract") -> None:
    sources = ("truth", other)
    runs = {s: json.loads((work / s / "ranks.json").read_text(encoding="utf-8")) for s in sources}
    arms: dict[str, Any] = {}
    for arm in ARMS:
        if arm not in runs["truth"]["ranks"]:
            continue
        arms[arm] = {}
        for k in (1, 5):
            hits = {
                s: {q: float(1 <= r <= k) for q, r in runs[s]["ranks"][arm].items()}
                for s in sources
            }
            diff = {q: hits[other][q] - hits["truth"][q] for q in hits["truth"]}
            arms[arm][f"hit@{k}"] = {
                "truth": stat(hits["truth"]),
                other: stat(hits[other]),
                f"{other}_minus_truth": stat(diff),
            }
    d5 = arms[PRIMARY]["hit@5"][f"{other}_minus_truth"]
    result = {
        "status": "PROVISIONAL (owner checked 3 of 50 pages and 10 of 40 questions, #288)",
        "issue": 340 if other == "tesseract" else 273,
        "questions": len(runs["truth"]["ranks"][PRIMARY]),
        "chunks": {s: runs[s]["n_chunks"] for s in sources},
        "bootstrap": {"seed": SEED, "resamples": RESAMPLES},
        "hardware": runs["truth"]["hardware"],
        "primary_arm": PRIMARY,
        "target": f"hit@5 difference >= -{MARGIN}",
        "verdict": verdict(d5["mean"], d5["ci95_books"][0]),
        "arms": arms,
        "ranks": {s: runs[s]["ranks"] for s in sources},  # 0 = not in the top 10
    }
    out_json.write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in result.items() if k != "ranks"}, indent=1))


def main() -> None:
    if sys.argv[1] == "run" and sys.argv[2] in SOURCES:
        outputs = Path(sys.argv[5]) if len(sys.argv) > 5 else None
        run(sys.argv[2], Path(sys.argv[3]), Path(sys.argv[4]), outputs)
    elif sys.argv[1] == "score":
        score(Path(sys.argv[2]), Path(sys.argv[3]), *sys.argv[4:5])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

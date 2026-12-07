"""Multi-chunk question set (issue #183): span draw, gold building, Recall@k scoring.

Rules are pre-registered in PREREG-183.md (section 5 for the rewritten set) and are not changed
after results. Subcommands (run from the repository root, after `fetch_book.py`, with
`uv run python -I`):

  spans                    draw the candidate spans (seed 1830) into data/multi/spans.json
  show A B                 print the chunks of candidate spans A..B-1 for the writer
  build FILE               turn the written questions in FILE into questions.multi.jsonl
  check                    leakage guard and word overlap for questions.multi.jsonl
  control [FLAGS]          print the control sample of unflagged questions (seed 1830)
  score [RANKINGS]         Recall@k, Hit@k, All@k with bootstrap intervals and the paired
                           differences, then the exploratory figures (BM25 against bge-m3, and
                           without the bridge questions); with no file it ranks with BM25 alone
                           and a random floor

A rankings file is JSON, {arm: {question id: [chunk ids, best first]}}, so any arm can be scored.
"""

from __future__ import annotations

import json
import math
import random
import re
import sys
import unicodedata
from collections import Counter
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np

HERE = Path(__file__).parent
DATA = HERE / "data"
MULTI = DATA / "multi"
OUT = HERE / "questions.multi.jsonl"
SEED = 183  # bootstrap resamples and the random floor
SPAN_SEED = 1830
N_SPANS = 150
SIZES = [2] * 6 + [3] * 3 + [4]
NAME_DF = (2, 8)  # a name must occur in this many eligible chunks
MIN_CHARS = 300
MIN_GAP = 2
TYPES = ("compare", "cause", "summary", "bridge")
PRIMARY = (
    ("4_bge_m3_bm25_rrf", "3_bge_m3_chunks"),
    ("4_bge_m3_bm25_rrf", "bm25_only"),
    ("5_rrf_plus_bge_reranker_top20", "4_bge_m3_bm25_rrf"),
)
N_BOOT = 2000
KS = (1, 5, 10)
TOKEN = re.compile(r"\w+", re.UNICODE)
WORD = re.compile(r"\w+(?:-\w+)*|[^\w\s]", re.UNICODE)


def tokens(text: str) -> list[str]:
    # Same as bench.py: lowercase words, no stemming (close to to_tsvector('simple')).
    return TOKEN.findall(text.lower())


def norm(text: str) -> str:
    return " ".join(tokens(unicodedata.normalize("NFC", text)))


def load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


# ---------------------------------------------------------------- spans


def proper_names(text: str) -> set[str]:
    """Runs of 2+ capitalised words, or one capitalised hyphenated word; not all-capital runs."""
    found: set[str] = set()
    run: list[str] = []
    for token in [*WORD.findall(unicodedata.normalize("NFC", text)), "."]:
        if token[0].isupper():
            run.append(token)
            continue
        if (len(run) >= 2 or (run and "-" in run[0])) and not all(w.isupper() for w in run):
            found.add(" ".join(run))
        run = []
    return found


def draw_spans(
    chunks: list[dict[str, Any]], seed: int = SPAN_SEED, n: int = N_SPANS
) -> list[dict[str, Any]]:
    """Spans of 2-4 chunks sharing a proper name, at least MIN_GAP apart, no chunk used twice."""
    rng = random.Random(seed)
    by_name: dict[str, list[int]] = {}
    for i, c in enumerate(chunks):
        if len(c["text"]) >= MIN_CHARS and "Phụ lục" not in c["section_path"]:
            for name in sorted(proper_names(c["text"])):
                by_name.setdefault(name, []).append(i)
    names = sorted(x for x, ids in by_name.items() if NAME_DF[0] <= len(ids) <= NAME_DF[1])
    rng.shuffle(names)
    sizes = SIZES.copy()
    rng.shuffle(sizes)
    used: set[int] = set()
    spans: list[dict[str, Any]] = []
    for name in names:
        if len(spans) == n:
            break
        free = [i for i in by_name[name] if i not in used]
        for size in range(min(sizes[len(spans) % len(sizes)], len(free)), 1, -1):
            picks = (sorted(rng.sample(free, size)) for _ in range(200))
            pick = next((p for p in picks if all(b - a >= MIN_GAP for a, b in pairwise(p))), None)
            if pick:
                spans.append({"name": name, "chunks": pick})
                used.update(pick)
                break
    return spans


# ---------------------------------------------------------------- gold


def copies_of(evidence: str, chunks: list[dict[str, Any]]) -> list[int]:
    """Every chunk holding the evidence sentence (the overlap copies), by position."""
    e = norm(evidence)
    return [i for i, c in enumerate(chunks) if e and e in norm(c["text"])]


def build_rows(
    written: list[dict[str, Any]], spans: list[dict[str, Any]], chunks: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Questions with one gold group per required part; returns (rows, problems)."""
    rows: list[dict[str, Any]] = []
    problems: list[str] = []
    for w in written:
        qid = f"n{w['span']}"
        span = spans[w["span"]]["chunks"]
        if w["type"] not in TYPES:
            problems.append(f"{qid}: unknown type {w['type']}")
        required = []
        for r in w["required"]:
            copies: set[int] = set()
            for e in [r, *r.get("alternatives", [])]:
                found = copies_of(e["evidence"], chunks)
                if e["chunk"] not in found:
                    problems.append(f"{qid}: evidence not in chunk {e['chunk']}")
                copies.update(found)
            required.append({**r, "copies": sorted(copies)})
        main_chunks = [r["chunk"] for r in required]
        if len(set(main_chunks)) < 2 or len(set(main_chunks)) != len(main_chunks):
            problems.append(f"{qid}: needs at least two distinct required chunks")
        if not set(main_chunks) <= set(span):
            problems.append(f"{qid}: a required chunk is outside the span {span}")
        if required and set.intersection(*(set(r["copies"]) for r in required)):
            problems.append(f"{qid}: one chunk holds every part")
        rows.append(
            {
                "id": qid,
                "kind": "multi",
                "type": w["type"],
                "question": w["question"],
                "answer": w["answer"],
                "shared_name": spans[w["span"]]["name"],
                "n_required": len(required),
                "required": required,
                "gold_groups": [r["copies"] for r in required],
                "section_paths": sorted({chunks[c]["section_path"] for c in main_chunks}),
                "closed_book_correct": None,
                "generator": "claude-sonnet-5-5",
            }
        )
    return rows, problems


# ---------------------------------------------------------------- scoring


def found_groups(ranked: list[int], groups: list[list[int]], k: int) -> int:
    """Number of required parts with any gold chunk in the top k."""
    top = set(ranked[:k])
    return sum(1 for g in groups if top & set(g))


def per_question(
    rankings: list[list[int]], groups: list[list[list[int]]], k: int
) -> dict[str, np.ndarray]:
    rec, hit, full = [], [], []
    for ranked, g in zip(rankings, groups, strict=True):
        f = found_groups(ranked, g, k)
        rec.append(f / len(g))
        hit.append(float(f >= 1))
        full.append(float(f == len(g)))
    return {
        f"recall@{k}": np.array(rec),
        f"hit@{k}": np.array(hit),
        f"all@{k}": np.array(full),
    }


def interval(values: np.ndarray, boot: np.ndarray) -> dict[str, float]:
    means = values[boot].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"mean": float(values.mean()), "lo": float(lo), "hi": float(hi)}


def boot_indices(n: int, seed: int = SEED, n_boot: int = N_BOOT) -> np.ndarray:
    return np.random.default_rng(seed).integers(0, n, size=(n_boot, n))


# ---------------------------------------------------------------- BM25 (as bench.py)


class BM25:
    def __init__(self, docs: list[str], k1: float = 1.2, b: float = 0.75) -> None:
        self.k1 = k1
        self.tf = [Counter(tokens(d)) for d in docs]
        dl = [sum(c.values()) for c in self.tf]
        avg = sum(dl) / len(docs)
        df: Counter[str] = Counter()
        for c in self.tf:
            df.update(c.keys())
        n = len(docs)
        self.idf = {t: math.log(1 + (n - d + 0.5) / (d + 0.5)) for t, d in df.items()}
        self.norm = [k1 * (1 - b + b * length / avg) for length in dl]

    def rank(self, query: str) -> list[int]:
        q = Counter(tokens(query))
        scores = []
        for tf, nm in zip(self.tf, self.norm, strict=True):
            s = 0.0
            for t, qc in q.items():
                c = tf.get(t)
                if c:
                    s += qc * c * (self.k1 + 1) / (c + nm) * self.idf[t]
            scores.append(s)
        return sorted(range(len(scores)), key=lambda i: (-scores[i], i))


def score_arm(
    name: str, rankings: list[list[int]], rows: list[dict[str, Any]], boot: np.ndarray
) -> dict[str, Any]:
    groups = [r["gold_groups"] for r in rows]
    out: dict[str, Any] = {"arm": name}
    per: dict[str, np.ndarray] = {}
    for k in KS:
        per.update(per_question(rankings, groups, k))
    for key, v in per.items():
        out[key] = interval(v, boot)
    for field in ("n_required", "type"):  # exploratory breakdowns
        labels = np.array([str(r.get(field)) for r in rows])
        out[f"by_{field}"] = {
            str(label): {
                "n": int((labels == label).sum()),
                **{
                    key: round(float(per[key][labels == label].mean()), 4)
                    for key in ("recall@5", "hit@5", "all@5")
                },
            }
            for label in sorted(set(labels))
        }
    out["_per"] = per
    return out


def paired(a: dict[str, Any], b: dict[str, Any], key: str, boot: np.ndarray) -> dict[str, float]:
    return interval(a["_per"][key] - b["_per"][key], boot)


def paired_all(
    scored: dict[str, dict[str, Any]], pairs: tuple[tuple[str, str], ...], boot: np.ndarray
) -> dict[str, dict[str, float]]:
    """Paired differences on Recall@5 and Hit@5, for the pairs whose two arms were scored."""
    return {
        f"{a} - {b} {key}": paired(scored[a], scored[b], key, boot)
        for a, b in pairs
        if a in scored and b in scored
        for key in ("recall@5", "hit@5")
    }


def exploratory(
    arms: dict[str, list[list[int]]], rows: list[dict[str, Any]], boot: np.ndarray
) -> dict[str, Any]:
    """Figures outside the pre-registration: BM25 against bge-m3, and no bridge questions."""
    dense, lexical = "3_bge_m3_chunks", "bm25_only"
    out: dict[str, Any] = {"bm25_minus_dense": {}}
    if dense in arms and lexical in arms:
        a, b = (score_arm(n, arms[n], rows, boot) for n in (lexical, dense))
        out["bm25_minus_dense"] = {k: paired(a, b, k, boot) for k in ("recall@5", "hit@5")}
    keep = [i for i, r in enumerate(rows) if r["type"] != "bridge"]
    kept = [rows[i] for i in keep]
    again = boot_indices(len(kept))
    scored = {n: score_arm(n, [rk[i] for i in keep], kept, again) for n, rk in arms.items()}
    out["without_bridge"] = {
        "n_questions": len(kept),
        "arms": {n: {k: s[k] for k in ("recall@5", "hit@5")} for n, s in scored.items()},
        "paired": paired_all(scored, PRIMARY, again),
    }
    return out


def fmt(iv: dict[str, float]) -> str:
    return f"{100 * iv['mean']:.1f} ({100 * iv['lo']:.1f} to {100 * iv['hi']:.1f})"


# ---------------------------------------------------------------- commands


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    chunks = load(DATA / "chunks.jsonl")
    MULTI.mkdir(parents=True, exist_ok=True)
    if cmd == "spans":
        spans = draw_spans(chunks)
        text = json.dumps(spans, ensure_ascii=False)
        (MULTI / "spans.json").write_text(text, encoding="utf-8")
        print(len(spans), "spans", Counter(len(s["chunks"]) for s in spans))
    elif cmd == "show":
        spans = json.loads((MULTI / "spans.json").read_text(encoding="utf-8"))
        for si in range(int(sys.argv[2]), int(sys.argv[3])):
            print(f"\n######## SPAN {si}  {spans[si]['name']}  chunks {spans[si]['chunks']}")
            for c in spans[si]["chunks"]:
                print(f"\n--- chunk {c} [{chunks[c]['section_path']}]\n{chunks[c]['text']}")
    elif cmd == "build":
        spans = json.loads((MULTI / "spans.json").read_text(encoding="utf-8"))
        written = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        rows, problems = build_rows(written, spans, chunks)
        for p in problems:
            print("PROBLEM", p)
        rows = [r for r in rows if not any(p.startswith(r["id"] + ":") for p in problems)]
        OUT.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        print(len(rows), "questions written to", OUT)
        print("parts", Counter(r["n_required"] for r in rows), Counter(r["type"] for r in rows))
    elif cmd == "check":
        rows = load(OUT)
        norm_chunks = [norm(c["text"]) for c in chunks]
        leaks = sum(any(norm(r["question"]) in p for p in norm_chunks) for r in rows)
        words = [set(tokens(c["text"])) for c in chunks]
        ov = []
        for r in rows:
            asked = set(tokens(r["question"]))
            gold = set().union(*(words[part["chunk"]] for part in r["required"]))
            ov.append(len(asked & gold) / max(len(asked), 1))
        share = float(np.mean([len(g) for r in rows for g in r["gold_groups"]]))
        print(f"{len(rows)} questions, leaks {leaks}, mean overlap with gold {np.mean(ov):.3f}")
        print(f"mean gold chunks per required part {share:.2f}")
        if leaks:
            raise SystemExit("leakage")
    elif cmd == "control":
        flagged = (
            set(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
            if len(sys.argv) > 2
            else set()
        )
        ids = sorted(r["id"] for r in load(OUT) if r["id"] not in flagged)
        print(random.Random(SPAN_SEED).sample(ids, 8))
    elif cmd == "score":
        rows = load(OUT)
        boot = boot_indices(len(rows))
        arms: dict[str, list[list[int]]] = {}
        if len(sys.argv) > 2:
            ranked = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
            arms = {arm: [by_id[r["id"]] for r in rows] for arm, by_id in ranked.items()}
        else:
            bm = BM25([c["text"] for c in chunks])
            arms["bm25_only"] = [bm.rank(r["question"]) for r in rows]
        rng = random.Random(SEED)
        arms["random_floor"] = [rng.sample(range(len(chunks)), len(chunks)) for _ in rows]
        scored = {n: score_arm(n, rk, rows, boot) for n, rk in arms.items()}
        for s in scored.values():
            print(
                s["arm"], {k: fmt(v) for k, v in s.items() if isinstance(v, dict) and "mean" in v}
            )
            print("  by parts", s["by_n_required"], "\n  by type", s["by_type"])
        differences = paired_all(scored, PRIMARY, boot)
        for name, d in differences.items():
            print(f"{name}: {fmt(d)}")
        extra = exploratory(arms, rows, boot)
        for key, d in extra["bm25_minus_dense"].items():
            print(f"exploratory, bm25_only - 3_bge_m3_chunks {key}: {fmt(d)}")
        kept = extra["without_bridge"]
        print(f"exploratory, without bridge questions ({kept['n_questions']} questions)")
        for name, values in kept["arms"].items():
            print(" ", name, {k: fmt(v) for k, v in values.items()})
        for name, d in kept["paired"].items():
            print(f"  {name}: {fmt(d)}")
        dump = {
            "n_questions": len(rows),
            "arms": {n: {k: v for k, v in s.items() if k != "_per"} for n, s in scored.items()},
            "paired": differences,
        }
        (MULTI / "results.json").write_text(json.dumps(dump, indent=1), encoding="utf-8")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

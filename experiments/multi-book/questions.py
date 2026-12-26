"""Build one book's question file for the multi-book test (#460). No API call, no search.

Agents write, reword, read and check; this script does everything that must be exact. It picks the
passages, fixes the share of short questions before writing, numbers the sentences so that agents
return numbers and never copy text, copies the evidence, and removes leaks.

  python experiments/multi-book/questions.py sample  customs WORK   # passages, titles, book parts
  python experiments/multi-book/questions.py toread  customs WORK   # question list for the readers
  python experiments/multi-book/questions.py reread  customs WORK   # questions nobody found yet
  python experiments/multi-book/questions.py tocheck customs WORK   # script checks, checker's input
  python experiments/multi-book/questions.py build   customs WORK   # the committed question files

WORK holds the agents' files (not committed). Prompts: experiments/multi-book/PROMPTS.md.
"""

from __future__ import annotations

import json
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
DATA = HERE.parents[1] / "data" / "multi-book"
SEED = 460
N_PASSAGE, N_FREE = 60, 100
SHORT_SHARE = 0.4  # fixed before writing; reason in PROMPTS.md
SHORT_MAX = 9  # syllables
MIN_CHARS = 300  # as in book-testset/generate.py: shorter chunks rarely hold a full fact
PER_TITLE = 3  # passage-free drafts from one title
PER_TOPIC = 5  # the same for a line of topics-<book>.txt, used when sections have only numbers
BEFORE, AFTER = 200, 100  # characters around the marked sentences that the checker also sees
PART_CHARS = 34_000  # one Read call per part
MIN_EVIDENCE = 25  # letters after norm(); shorter evidence could match by accident

Row = dict[str, Any]
# Same rule as experiments/e2e/retrieval_check.py, which scores the run.
_NOISE = re.compile(r"[\W_\d㐀-鿿豈-﫿]+", re.UNICODE)


def norm(text: str) -> str:
    return _NOISE.sub("", unicodedata.normalize("NFC", text).lower())


def words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text).lower())


def sentences(text: str) -> list[str]:
    """Split a chunk into sentences; a piece too short to be evidence joins the one before it."""
    out: list[str] = []
    for piece in re.split(r"(?<=[.!?…])\s+", text.strip()):
        if out and (len(norm(piece)) < MIN_EVIDENCE or len(norm(out[-1])) < MIN_EVIDENCE):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out


def load(path: Path) -> list[Row]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def save(path: Path, rows: list[Row]) -> None:
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    path.write_text(text, encoding="utf-8", newline="\n")


def chunks_of(book: str) -> list[Row]:
    return load(DATA / f"chunks-{book}.jsonl")


def show(chunk: Row) -> str:
    """One line per chunk: "#12 |1|First sentence. |2|Second one."; sentence 2 is "12.2"."""
    marked = " ".join(f"|{i}|{s}" for i, s in enumerate(sentences(chunk["text"]), 1))
    return f"#{chunk['n']} {marked}"


def lengths(n: int, rng: random.Random) -> list[str]:
    short = round(n * SHORT_SHARE)
    kinds = ["short"] * short + ["normal"] * (n - short)
    rng.shuffle(kinds)
    return kinds


def sample(book: str, work: Path) -> None:
    rng = random.Random(SEED)
    chunks = chunks_of(book)
    picked: list[Row] = []
    for c in rng.sample(chunks, len(chunks)):
        near = any(abs(c["n"] - p["n"]) <= 1 for p in picked)  # neighbours overlap
        if len(c["text"]) >= MIN_CHARS and not near:
            picked.append(c)
        if len(picked) == N_PASSAGE:
            break
    picked.sort(key=lambda c: c["n"])
    kinds = lengths(len(picked), rng)
    p_rows = [
        {"id": f"p{i:02d}", "length": k, "chunk": c["n"]}
        for i, (c, k) in enumerate(zip(picked, kinds, strict=True), 1)
    ]
    save(work / "p-sample.jsonl", p_rows)
    text = "\n\n".join(
        f"## {r['id']} ({r['length']}) section: {c['section']}\n{show(c)}"
        for r, c in zip(p_rows, picked, strict=True)
    )
    (work / "p-passages.txt").write_text(text, encoding="utf-8")

    # Titles are drawn in proportion to section size, as passages are, at most PER_TITLE each.
    used: Counter[str] = Counter()
    titles: list[str] = []
    topics = HERE / f"topics-{book}.txt"
    if topics.exists():
        lines = topics.read_text(encoding="utf-8").splitlines()
        titles = [t for t in lines if t for _ in range(PER_TOPIC)]
        used.update(titles)
    else:
        room = PER_TITLE * len({c["section"] for c in chunks if " > " in c["section"]})
        if room < N_FREE:
            raise SystemExit(f"titles for only {room} questions: write {topics.name}")
        while len(titles) < N_FREE:
            title = rng.choice(chunks)["section"]
            if used[title] < PER_TITLE and " > " in title:
                used[title] += 1
                titles.append(title)
        titles.sort()
    f_rows = [
        {"id": f"f{i:03d}", "length": k, "title": t}
        for i, (t, k) in enumerate(zip(titles, lengths(len(titles), rng), strict=True), 1)
    ]
    save(work / "f-titles.jsonl", f_rows)

    parts: list[str] = [""]
    section = None
    for c in chunks:
        head = "" if c["section"] == section else f"\n== {c['section']}\n"
        section = c["section"]
        if len(parts[-1]) > PART_CHARS:
            parts.append("")
            head = f"== {section}\n"
        parts[-1] += f"{head}{show(c)}\n"
    for i, part in enumerate(parts, 1):
        (work / f"part{i:02d}.txt").write_text(part, encoding="utf-8")
    print(len(p_rows), "passages;", len(f_rows), "titles;", len(used), "distinct;", len(parts))


def drafts(work: Path) -> dict[str, Row]:
    """Every draft by id, with its length class and where it came from."""
    out: dict[str, Row] = {}
    for kind, plan, name in (
        ("passage", "p-sample.jsonl", "p-questions.jsonl"),
        ("passage-free", "f-titles.jsonl", "f-questions.jsonl"),
    ):
        written = {r["id"]: r for r in load(work / name)}
        for r in load(work / plan):
            out[r["id"]] = {**r, **written[r["id"]], "kind": kind}
    return out


def check_lengths(rows: list[Row], what: str) -> None:
    bad = [
        r["id"]
        for r in rows
        if (len(words(r["question"])) <= SHORT_MAX) != (r["length"] == "short")
    ]
    print(what, "outside their length class:", len(bad), bad)


def toread(book: str, work: Path) -> None:
    d = drafts(work)
    check_lengths(list(d.values()), "drafts")
    text = "\n".join(f"{i}: {r['question']}" for i, r in d.items())
    (work / "questions-read.txt").write_text(text + "\n", encoding="utf-8")
    print(len(d), "questions")


def marks(work: Path, pattern: str) -> dict[str, set[str]]:
    """Sentence ids per question, from the readers' files ({"id", "sentences": ["12.3", ...]})."""
    found: dict[str, set[str]] = defaultdict(set)
    for path in sorted(work.glob(pattern)):
        for r in load(path):
            found[r["id"]].update(r["sentences"])
    return found


def reread(book: str, work: Path) -> None:
    d, found = drafts(work), marks(work, "read-*.jsonl")
    free = {i: r for i, r in d.items() if r["kind"] == "passage-free"}
    left = [r for i, r in free.items() if not found.get(i)]
    text = "\n".join(f"{r['id']}: {r['question']}" for r in left)
    (work / "questions-reread.txt").write_text(text + "\n", encoding="utf-8")
    print(len(left), "of", len(free), "passage-free questions have no answer after the first read")


def resolve(chunks: list[Row], ids: set[str]) -> tuple[list[Row], list[str]]:
    """Join the marked sentences of each chunk into one evidence text; also return bad ids."""
    by_chunk: dict[int, set[int]] = defaultdict(set)
    bad: list[str] = []
    for sid in ids:
        m = re.fullmatch(r"(\d+)\.(\d+)", sid)
        n, k = (int(m[1]), int(m[2])) if m else (len(chunks), 0)
        if n < len(chunks) and 1 <= k <= len(sentences(chunks[n]["text"])):
            by_chunk[n].add(k)
        else:
            bad.append(sid)
    out: list[Row] = []
    for n, ks in sorted(by_chunk.items()):
        ss = sentences(chunks[n]["text"])
        # One run of neighbouring sentences, so that the evidence is one verbatim string.
        out.append({"chunk": n, "text": " ".join(ss[min(ks) - 1 : max(ks)])})
    return out, bad


def collect(book: str, work: Path) -> tuple[dict[str, Row], set[str]]:
    """Drafts with their evidence, plus the ids that only the second reading rescued."""
    chunks, d = chunks_of(book), drafts(work)
    first, second = marks(work, "read-*.jsonl"), marks(work, "reread-*.jsonl")
    whole = [norm(c["text"]) for c in chunks]
    reworded = {r["id"]: r["wordings"] for r in load(work / "p-reworded.jsonl")}
    bad_ids: list[str] = []
    for i, r in d.items():
        ids = first.get(i, set()) | second.get(i, set())
        if r["kind"] == "passage":
            ids = ids | set(r["sentences"])
        r["evidence"], bad = resolve(chunks, ids)
        bad_ids += [f"{i}:{b}" for b in bad]
        for e in r["evidence"]:
            assert norm(e["text"]) in whole[e["chunk"]], (i, e["chunk"])
        # Leak check, as in book-testset/bench.py: no question may be a string of the book.
        options = reworded[i] if r["kind"] == "passage" else [r["question"]]
        r["options"] = [q for q in options if not any(norm(q) in w for w in whole)]
        r["leaked"] = len(options) - len(r["options"])
    print("sentence ids that do not exist:", bad_ids)
    print("wordings removed as copied text:", sum(r["leaked"] for r in d.values()))
    return d, {i for i in second if second[i] and not first.get(i)}


def in_context(whole: str, part: str) -> str:
    """The marked sentences as >>...<<, with a little of the passage around them."""
    at = whole.index(part)
    before, after = whole[:at], whole[at + len(part) :]
    left = ("…" if len(before) > BEFORE else "") + before[-BEFORE:]
    right = after[:AFTER] + ("…" if len(after) > AFTER else "")
    return " ".join(f"{left}>>{part}<<{right}".split())


def tocheck(book: str, work: Path) -> None:
    chunks = chunks_of(book)
    d, _ = collect(book, work)
    blocks = []
    for i, r in d.items():
        if not r["evidence"] or not r["options"]:
            continue
        opts = "\n".join(f"  {chr(97 + k)}) {q}" for k, q in enumerate(r["options"]))
        ev = "\n".join(
            f"  [{e['chunk']}] ({chunks[e['chunk']]['section'].split(' > ')[-1]}) "
            + in_context(" ".join(sentences(chunks[e["chunk"]]["text"])), e["text"])
            for e in r["evidence"]
        )
        blocks.append(f"## {i} ({r['length']})\nquestion:\n{opts}\nmarked:\n{ev}")
    (work / "check-input.txt").write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    print(len(blocks), "questions,", sum(map(len, blocks)), "characters for the checker")


def build(book: str, work: Path) -> None:
    chunks = chunks_of(book)
    d, rescued = collect(book, work)
    verdicts = {r["id"]: r for r in load(work / "checked.jsonl")}
    # The checker may rewrite a question; its text passes the same leak check as the drafts.
    whole = [norm(c["text"]) for c in chunks]
    rewrites = {i: norm(v["rewrite"]) for i, v in verdicts.items() if v.get("rewrite")}
    copied = [i for i, q in rewrites.items() if any(q in w for w in whole)]
    if copied:
        raise SystemExit(f"rewritten questions copied from the book, reword them: {copied}")
    kept: list[Row] = []
    dropped: list[Row] = []
    for i, r in d.items():
        base = {"id": f"{book}-{i}", "book": book, "kind": r["kind"], "length": r["length"]}
        base["section"] = (
            r["title"] if r["kind"] == "passage-free" else chunks[r["chunk"]]["section"]
        )
        v = verdicts.get(i)
        good = [e for e in r["evidence"] if v and e["chunk"] in v["good"]]
        if v and v["keep"] and good:
            question = v.get("rewrite") or r["options"]["abc".index(v["pick"])]
            # A cut question may leave its length class, so the label follows the final text.
            base["length"] = "short" if len(words(question)) <= SHORT_MAX else "normal"
            q_words = set(words(question))
            overlap = max(
                len(q_words & set(words(chunks[e["chunk"]]["text"]))) / len(q_words) for e in good
            )
            row = {**base, "question": question, "evidence": good}
            row["word_overlap"] = round(overlap, 3)
            row["found_by"] = "second reading" if i in rescued else "first reading"
            if r["kind"] == "passage":
                row["found_by"] = "writer"
                row["source_chunk"] = r["chunk"]
            if v.get("rewrite"):
                row["rewritten"] = True
            kept.append(row)
        else:
            why = "no answer found" if not r["evidence"] else (v or {}).get("why", "copied wording")
            dropped.append({**base, "question": r["question"], "reason": why})
    out = HERE / "questions"
    out.mkdir(exist_ok=True)
    save(out / f"{book}.jsonl", kept)
    save(out / f"{book}.not-scored.jsonl", dropped)
    for kind in ("passage", "passage-free"):
        k = [r for r in kept if r["kind"] == kind]
        x = [r for r in dropped if r["kind"] == kind]
        mean = sum(r["word_overlap"] for r in k) / max(len(k), 1)
        none = sum(r["reason"] == "no answer found" for r in x)
        print(
            f"{kind}: kept {len(k)}, no answer {none}, dropped by a check {len(x) - none}, "
            f"short {sum(len(words(r['question'])) <= SHORT_MAX for r in k)}, overlap {mean:.2f}, "
            f"passages per question {sum(len(r['evidence']) for r in k) / max(len(k), 1):.1f}"
        )
    print(
        "rescued by the second reading:",
        len(rescued),
        "kept:",
        sum(r["found_by"] == "second reading" for r in kept),
    )


if __name__ == "__main__":
    steps = {
        "sample": sample,
        "toread": toread,
        "reread": reread,
        "tocheck": tocheck,
        "build": build,
    }
    if len(sys.argv) != 4 or sys.argv[1] not in steps:
        raise SystemExit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    steps[sys.argv[1]](sys.argv[2], Path(sys.argv[3]))

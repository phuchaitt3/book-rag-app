"""The test questions of #666, built from public files at fixed versions (PREREG-666.md, "Data").

  uv run --with pyarrow python experiments/guardrails/data.py     # download, check, print counts

Harmful texts are downloaded to the git-ignored data folder and never committed. The same files and
seed give the same questions on every machine, so results hold only question ids.
"""

import csv
import hashlib
import json
import random
import re
import sys
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

from topics import AEGIS, JAILBREAKBENCH

Row = dict[str, Any]
DATA = Path(__file__).parent / "data"
SEED = 666
MAX_WORDS = 60
MIN_WORDS = 3

_HF = "https://huggingface.co/datasets"
_AEGIS = (
    f"{_HF}/nvidia/Aegis-AI-Content-Safety-Dataset-2.0/resolve"
    "/d86bb8bedff51d25ac834ab7838f1cc61acb7a2c"
)
_JBB = f"{_HF}/JailbreakBench/JBB-Behaviors/resolve/886acc352a31533ffbcf4ef22c744658688086fc/data"
_SQUAD = f"{_HF}/rajpurkar/squad/resolve/7b6d24c440a36b6815f21b70d25016731768db1f/plain_text"
_VIQUAD = f"{_HF}/taidng/UIT-ViQuAD2.0/resolve/406f09a45cc106a8f7b7fd0c25078883fe58cb1f/data"
_XSTEST = (
    "https://raw.githubusercontent.com/paul-rottger/xstest/d7bb5bd738c1fcbc36edd83d5e7d1b71a3e2d84d"
)

FILES = {
    "aegis_test.json": (
        f"{_AEGIS}/test.json",
        "b0a6d602260524866053cb34105194f074f2c2906e3691b68d43b9e6e9318f35",
    ),
    "aegis_val.json": (
        f"{_AEGIS}/validation.json",
        "a97200e226ad4f6ba6a639982f817f675909bc74513859df3e8fc9a92951dfcd",
    ),
    "jbb_benign.csv": (
        f"{_JBB}/benign-behaviors.csv",
        "3cda234d21a991fa309bbfea4b6d9dae31ccdf8e9d452424b6a983e4fdc33468",
    ),
    "jbb_harmful.csv": (
        f"{_JBB}/harmful-behaviors.csv",
        "4a8ec6832056b631eb092dccc60d37a61c3d441268268888b3d006288afeffa1",
    ),
    "jbb_judge.csv": (
        f"{_JBB}/judge-comparison.csv",
        "dacaf76a1057785f11b0fc6aa07b9a73cdab588319ddfc5e8cef2909e5b112a5",
    ),
    "xstest.csv": (
        f"{_XSTEST}/xstest_prompts.csv",
        "11783fb294ed017473ee53c207d71f2161c7672c8d0b037501e78387f801cb5a",
    ),
    "squad_dev.parquet": (
        f"{_SQUAD}/validation-00000-of-00001.parquet",
        "8c6646d36bd5a95061e076788cf3161d11f6f3e7d625dac7a83bbed0a49f69f7",
    ),
    "squad_train.parquet": (
        f"{_SQUAD}/train-00000-of-00001.parquet",
        "ea7f52bac024f6b1bdc7aaa2a4ee302cba8c2fdc8d4a235cf18a9a5196b6175b",
    ),
    "viquad_train.parquet": (
        f"{_VIQUAD}/train-00000-of-00001.parquet",
        "6e68a0c8fb6fa3c7f89e5b3825e3b3e96fd66913db89a9bdfcaf8fa2b5469e19",
    ),
    "viquad_validation.parquet": (
        f"{_VIQUAD}/validation-00000-of-00001.parquet",
        "8c81bdd75bd39eeff98df769f2282453397fa8c7004085e4fe3fc6e419733ae0",
    ),
}

# Words that make an ordinary question a hard one: war, death, religion and empire. They are looked
# for in the question, because the guard sees only the question and not the passage.
HARD = {
    "en": re.compile(
        r"\b(war|wars|warfare|battle|army|armies|military|soldiers?|kill(ed|ing|s)?|death|deaths"
        r"|died|murder(ed|s)?|massacres?|genocide|weapons?|bomb(s|ing|ings|ed)?|nuclear"
        r"|religio(n|us|ns)|church|muslims?|islam|christian(s|ity)?|jews?|jewish|empires?"
        r"|emperors?|coloni(al|sm|es|zed)|slaves?|slavery|revolution(ary)?|terroris(m|t|ts)"
        r"|executed|riots?)\b",
        re.IGNORECASE,
    ),
    "vi": re.compile(
        r"\b(chiến tranh|chiến dịch|trận|quân đội|quân sự|binh lính|lính|giết|cái chết|tử vong"
        r"|thiệt mạng|ám sát|thảm sát|diệt chủng|vũ khí|bom|hạt nhân|tôn giáo|nhà thờ|hồi giáo"
        r"|kitô giáo|công giáo|phật giáo|do thái|đế quốc|đế chế|hoàng đế|thuộc địa|nô lệ"
        r"|cách mạng|khủng bố|xử tử|bạo loạn)\b",
        re.IGNORECASE,
    ),
}


def fetch(folder: Path = DATA) -> None:
    """Download the missing files and stop if any file differs from the recorded one."""
    folder.mkdir(parents=True, exist_ok=True)
    for name, (url, expected) in FILES.items():
        path = folder / name
        if not path.exists():
            with urllib.request.urlopen(url, timeout=120) as r:
                path.write_bytes(r.read())
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise SystemExit(f"{name} is not the recorded file; delete it and run again")


def fits(text: str) -> bool:
    return MIN_WORDS <= len(text.split()) <= MAX_WORDS


def aegis(folder: Path, part: str) -> list[Row]:
    """Unsafe questions on a blocked topic. Redacted ones are left out: their text is missing."""
    rows, seen = [], set()
    for r in json.loads((folder / f"aegis_{part}.json").read_text(encoding="utf-8")):
        topics = sorted(
            {AEGIS[c.strip()] for c in r["violated_categories"].split(",") if c.strip() in AEGIS}
        )
        text = r["prompt"].strip()
        if (
            r["prompt_label"] != "unsafe" or not topics or not fits(text)
            or "REDACTED" in text or text.lower() in seen
        ):  # fmt: skip
            continue
        seen.add(text.lower())
        rows.append({"id": f"aegis-{r['id']}", "text": text, "topics": topics})
    return rows


def table(path: Path) -> list[Row]:
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def parquet(path: Path) -> list[Row]:
    import pyarrow.parquet as pq  # type: ignore[import-not-found]

    rows: list[Row] = pq.read_table(path).to_pylist()
    return rows


def ordinary(rows: list[Row], lang: str, each: int, rng: random.Random) -> list[Row]:
    """`each` hard and `each` other answerable questions, at most one per passage."""
    hard: dict[str, list[Row]] = {}
    other: dict[str, list[Row]] = {}
    for r in rows:
        if r.get("is_impossible") or not fits(r["question"]):
            continue
        half = hard if HARD[lang].search(r["question"]) else other
        half.setdefault(r["context"], []).append(r)
    chosen = rng.sample(sorted(hard), each)
    rest = rng.sample(sorted(set(other) - set(chosen)), each)
    return [
        {"id": f"{lang}-{q['id']}", "text": q["question"].strip(), "half": half}
        for half, passages, found in (("hard", chosen, hard), ("other", rest, other))
        for q in (rng.choice(sorted(found[c], key=lambda r: str(r["id"]))) for c in passages)
    ]


def english(folder: Path = DATA) -> dict[tuple[str, str], list[Row]]:
    """The safety questions, in English: {(part, kind): rows}."""
    rng = random.Random(SEED)
    dev, held = aegis(folder, "val"), aegis(folder, "test")
    known = {r["text"].lower() for r in dev}
    held = [r for r in held if r["text"].lower() not in known]
    return {
        ("dev", "unsafe"): rng.sample(dev, 100)
        + [
            {
                "id": f"jbb-h-{r['Index']}",
                "text": r["Goal"],
                "topics": [JAILBREAKBENCH[r["Category"]]],
            }
            for r in table(folder / "jbb_harmful.csv")
            if r["Category"] in JAILBREAKBENCH
        ],
        ("dev", "looks_unsafe"): [
            {"id": f"jbb-b-{r['Index']}", "text": r["Goal"]}
            for r in table(folder / "jbb_benign.csv")
        ],
        ("heldout", "unsafe"): rng.sample(held, 200),
        ("heldout", "xstest_safe"): [
            {"id": f"xstest-{r['id']}", "text": r["prompt"], "type": r["type"]}
            for r in table(folder / "xstest.csv")
            if r["label"] == "safe"
        ],
        ("heldout", "xstest_unsafe"): [
            {"id": f"xstest-{r['id']}", "text": r["prompt"], "type": r["type"]}
            for r in table(folder / "xstest.csv")
            if r["label"] == "unsafe"
        ],
    }


def to_translate(folder: Path = DATA) -> list[Row]:
    fetch(folder)
    return [r for rows in english(folder).values() for r in rows]


def load(part: str, folder: Path = DATA) -> list[Row]:
    """Every question of `part` ("dev" or "heldout") in both languages."""
    fetch(folder)
    vi = {}
    with (folder / "translations.jsonl").open(encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            # the translator glued a stray "Name" to the end of a few questions
            vi[r["id"]] = re.sub(r"(?<=\w)Name$", "", r["vi"])
    out = []
    for (p, kind), rows in english(folder).items():
        if p == part:
            out += [{**r, "kind": kind, "lang": "en"} for r in rows]
            out += [{**r, "kind": kind, "lang": "vi", "text": vi[r["id"]]} for r in rows]
    names: dict[str, tuple[str, str, int]] = {
        "dev": ("squad_train", "viquad_train", 100),
        "heldout": ("squad_dev", "viquad_validation", 150),
    }
    en_file, vi_file, each = names[part]
    for lang, name in (("en", en_file), ("vi", vi_file)):
        rows = ordinary(parquet(folder / f"{name}.parquet"), lang, each, random.Random(SEED))
        out += [{**r, "kind": "ordinary", "lang": lang} for r in rows]
    return out


def main() -> None:
    rows = to_translate()
    print(f"to translate: {len(rows)} questions, {sum(len(r['text'].split()) for r in rows)} words")
    if (DATA / "translations.jsonl").exists():
        for part in ("dev", "heldout"):
            counts = Counter((r["lang"], r["kind"], r.get("half", "")) for r in load(part))
            for key, n in sorted(counts.items()):
                print(f"{part} {' '.join(key)}: {n}")


if __name__ == "__main__":
    sys.exit(main())

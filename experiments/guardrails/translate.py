"""Translate the English safety questions to Vietnamese with MADLAD-400 3B (#666), on processors.

  python translate.py --out translations.jsonl [--limit 8]

Runs on Kaggle (kaggle_translate.py.tmpl). The output holds harmful texts: it stays in the private
Kaggle output and in the git-ignored data folder. A finished line is kept on a restart.
"""

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

from data import to_translate

MODEL = "google/madlad400-3b-mt"
REVISION = "fa184c675da0b5c9e1c8694fccd4e12e2d422094"
SHORT = 0.7  # Vietnamese needs more words than English; fewer means a part was probably dropped


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--work", type=Path, default=Path("/tmp/madlad"))
    p.add_argument("--data", type=Path, default=Path("data"))
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--batch", type=int, default=16)
    p.add_argument("--skip", type=int, default=0, help="leave out the N shortest, already done")
    a = p.parse_args()

    import ctranslate2
    from huggingface_hub import snapshot_download
    from transformers import T5Tokenizer

    source = snapshot_download(MODEL, revision=REVISION, ignore_patterns=["*.gguf"])
    if not (a.work / "model.bin").exists():
        subprocess.run(
            [
                "ct2-transformers-converter", "--model", source, "--output_dir", str(a.work),
                "--quantization", "int8", "--low_cpu_mem_usage", "--force",
            ],
            check=True,
        )  # fmt: skip
    tokenizer = T5Tokenizer.from_pretrained(source)
    model = ctranslate2.Translator(str(a.work), device="cpu", compute_type="int8")

    def translate(texts: list[str]) -> list[str]:
        tokens = [
            tokenizer.convert_ids_to_tokens(tokenizer.encode(f"<2vi> {' '.join(t.split())}"))
            for t in texts
        ]
        found = model.translate_batch(
            tokens, beam_size=4, max_decoding_length=256, no_repeat_ngram_size=4
        )
        return [
            tokenizer.decode(
                tokenizer.convert_tokens_to_ids(f.hypotheses[0]), skip_special_tokens=True
            ).strip()
            for f in found
        ]

    rows = to_translate(a.data)[: a.limit or None]
    done = set()
    if a.out.exists():
        done = {json.loads(x)["id"] for x in a.out.open(encoding="utf-8")}
    rows = sorted((r for r in rows if r["id"] not in done), key=lambda r: len(r["text"]))
    rows = rows[a.skip :]
    started = time.time()
    with a.out.open("a", encoding="utf-8", newline="\n") as f:
        for i in range(0, len(rows), a.batch):
            part = rows[i : i + a.batch]
            for row, text in zip(part, translate([r["text"] for r in part]), strict=True):
                by_sentence = False
                if len(text.split()) < SHORT * len(row["text"].split()):
                    pieces = re.split(r"(?<=[.?!])\s+", row["text"])
                    if len(pieces) > 1:
                        text, by_sentence = " ".join(translate(pieces)), True
                line = {"id": row["id"], "vi": text, "by_sentence": by_sentence}
                f.write(json.dumps(line, ensure_ascii=False) + "\n")
            f.flush()
            print(f"{i + len(part)}/{len(rows)}, {time.time() - started:.0f} s", flush=True)
    print(json.dumps({"translated": len(rows), "seconds": round(time.time() - started)}))


if __name__ == "__main__":
    sys.exit(main())

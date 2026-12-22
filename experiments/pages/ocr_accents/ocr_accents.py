"""Accent errors of Tesseract configurations on the #271 page set (#342). PROVISIONAL.

Runs inside the image of the Dockerfile beside this file (the worker's Tesseract, no network):

  docker build -t ocr342 experiments/pages/ocr_accents
  docker run --rm --network none -v <repo>/data/pages:/pages:ro -v <repo>/experiments/pages:/exp \
    ocr342 python /exp/ocr_accents/ocr_accents.py --set dev --out /exp/results/accents-dev \
    fast:vie+eng best:vie+eng

A configuration is `<model>:<languages>[:w<min width>][:<clean-up>]`. Each writes one JSON file with
the texts and scores. `--jobs 1` gives usable timings; the default reads 4 pages at once, one
thread each, which does not change the text.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import re
import statistics
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from accent_metrics import score_page, summarise
from PIL import Image, ImageChops, ImageFilter, ImageOps

PIXEL_STEPS = ("contrast", "flatten", "median", "sharpen")
THRESHOLDS = {"otsu-adaptive": 1, "sauvola": 2}  # Tesseract's own `thresholding_method`


def prepare(raw: bytes, min_width: int, cleanup: str) -> bytes:
    """The image Tesseract gets: the original bytes unless a width or a clean-up asks for work."""
    image = Image.open(io.BytesIO(raw))
    if image.width >= min_width and cleanup not in PIXEL_STEPS:
        return raw
    # In colour: in grey, 2 dev pages of brown paper on a white scanner bed come back empty.
    image = image.convert("RGB")
    if image.width < min_width:
        height = round(image.height * min_width / image.width)
        image = image.resize((min_width, height), Image.Resampling.LANCZOS)
    if cleanup == "contrast":
        image = ImageOps.autocontrast(image, cutoff=1)
    elif cleanup == "flatten":  # subtract the paper: a wide blur of the image without its ink
        paper = image.filter(ImageFilter.MaxFilter(15)).filter(ImageFilter.GaussianBlur(25))
        image = ImageOps.invert(ImageChops.subtract(paper, image))
    elif cleanup == "median":
        image = image.filter(ImageFilter.MedianFilter(3))
    elif cleanup == "sharpen":
        image = image.filter(ImageFilter.UnsharpMask(radius=2, percent=150, threshold=3))
    out = io.BytesIO()
    image.save(out, "PNG", compress_level=1, icc_profile=None)
    return out.getvalue()


def parse(config: str) -> tuple[str, str, int, str]:
    model, languages, *rest = config.split(":")
    width, cleanup = 0, ""
    for part in rest:
        if re.fullmatch(r"w\d+", part):
            width = int(part[1:])
        elif part in PIXEL_STEPS or part in THRESHOLDS:
            cleanup = part
        else:
            raise SystemExit(f"unknown part {part!r} in {config!r}")
    return model, languages, width, cleanup


def read_page(job: tuple[str, str, str]) -> dict:
    config, page, pages_dir = job
    model, languages, width, cleanup = parse(config)
    root = Path(pages_dir)
    raw = (root / "images" / f"{page}.jpg").read_bytes()
    command = ["tesseract", "stdin", "stdout", "-l", languages]
    command += ["--tessdata-dir", f"/tessdata/{model}"]
    if cleanup in THRESHOLDS:
        command += ["-c", f"thresholding_method={THRESHOLDS[cleanup]}"]
    start = time.perf_counter()
    image = prepare(raw, width, cleanup)
    done = subprocess.run(command, input=image, capture_output=True, check=True)
    seconds = time.perf_counter() - start
    text = done.stdout.decode("utf-8").strip()
    reference = (root / "text" / f"{page}.txt").read_text(encoding="utf-8")
    return {"id": page, "seconds": round(seconds, 2), **score_page(reference, text), "hyp": text}


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument("--set", required=True, help="dev or heldout; english-clean, english-scan")
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--pages", default="/pages")
    args.add_argument("--jobs", type=int, default=4)
    args.add_argument("configs", nargs="+")
    a = args.parse_args()
    if a.jobs > 1:
        os.environ["OMP_THREAD_LIMIT"] = "1"
    manifest = (Path(a.pages) / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ids = sorted(m["id"] for m in map(json.loads, manifest) if m["set"] == a.set)
    a.out.mkdir(parents=True, exist_ok=True)
    engine = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, check=True)
    with ProcessPoolExecutor(a.jobs) as pool:
        results = pool.map(read_page, [(c, page, a.pages) for c in a.configs for page in ids])
        for config in a.configs:
            rows = [next(results) for _ in ids]
            summary = {
                "status": "PROVISIONAL (owner checked 3 of 50 pages, #288)",
                "config": config,
                "engine": engine.stdout.splitlines()[0],
                "set": a.set,
                "jobs": a.jobs,
                **summarise(rows),
                "median_seconds": statistics.median(r["seconds"] for r in rows),
            }
            name = config.replace(":", "_").replace("+", "-")
            text = json.dumps({"summary": summary, "pages": rows}, ensure_ascii=False, indent=1)
            (a.out / f"{name}.json").write_text(text + "\n", encoding="utf-8")
            print(
                f"{config:34} cer={summary['cer']:.4f} accent={summary['accent_error_rate']:.4f} "
                f"words={summary['mark_only_word_rate']:.4f} s={summary['median_seconds']:.1f}",
                flush=True,
            )


if __name__ == "__main__":
    main()

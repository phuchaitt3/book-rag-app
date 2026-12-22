"""Draw the English check pages (#342), in the page set's layout. Runs in the ocr342 image.

Usage: python english_pages.py <origin.txt> <out_dir>      # Project Gutenberg 2009, plain text

Writes sets `english-clean` and `english-scan`: the same 10 pages, clean and degraded.
"""

from __future__ import annotations

import json
import random
import re
import sys
import textwrap
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SEED = 342
PAGES = 10
SIZE = (1748, 2480)  # A5 at 300 dpi
FONT = "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf"


def prose(source: str) -> list[str]:
    """Paragraphs of 300 to 600 characters from the body of the book, in book order."""
    body = source.split("*** START OF")[1].split("*** END OF")[0]
    paragraphs = [" ".join(p.split()) for p in re.split(r"\n\s*\n", body)]
    return [p for p in paragraphs if 300 <= len(p) <= 600 and "_" not in p and p.isascii()]


def draw(paragraphs: list[str]) -> Image.Image:
    page = Image.new("RGB", SIZE, "white")
    pen, font = ImageDraw.Draw(page), ImageFont.truetype(FONT, 46)
    y = 220
    for paragraph in paragraphs:
        for line in textwrap.wrap(paragraph, 62, break_on_hyphens=False):
            pen.text((200, y), line, font=font, fill="black")
            y += 60
        y += 30
    assert y < SIZE[1] - 100
    return page


def degrade(page: Image.Image, rng: random.Random) -> Image.Image:
    page = page.rotate(rng.uniform(-0.6, 0.6), Image.Resampling.BICUBIC, fillcolor="white")
    page = page.resize((1280, round(page.height * 1280 / page.width)), Image.Resampling.LANCZOS)
    page = page.filter(ImageFilter.GaussianBlur(0.8))
    page = ImageChops.multiply(page, Image.new("RGB", page.size, (214, 196, 165)))
    page = ImageChops.add(page, Image.new("RGB", page.size, (40, 34, 28)))  # faded ink
    noise = Image.frombytes("L", page.size, rng.randbytes(page.width * page.height))
    return Image.blend(page, noise.convert("RGB"), 0.12)


def main() -> None:
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    rng = random.Random(SEED)
    paragraphs = prose(source.read_text(encoding="utf-8-sig"))
    (out / "images").mkdir(parents=True, exist_ok=True)
    (out / "text").mkdir(exist_ok=True)
    manifest = []
    for number, start in enumerate(sorted(rng.sample(range(len(paragraphs) - 3), PAGES))):
        chosen = paragraphs[start : start + 3]
        for kind, image in (("clean", draw(chosen)), ("scan", degrade(draw(chosen), rng))):
            name = f"en{number:02}{kind}"
            quality = 95 if kind == "clean" else 40
            image.save(out / "images" / f"{name}.jpg", quality=quality)
            (out / "text" / f"{name}.txt").write_text("\n".join(chosen), encoding="utf-8")
            manifest.append(json.dumps({"id": name, "set": f"english-{kind}"}))
    (out / "manifest.jsonl").write_text("\n".join(manifest) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()

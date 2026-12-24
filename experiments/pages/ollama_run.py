"""Read pages of the #271 set with a vision model served by a local Ollama (#366).

Usage:
    python experiments/pages/ollama_run.py <pages_dir> <out_dir> --model <name> --prompt en|alt
        --mode game|night [--set dev|heldout] [--ids <id> ...]

Needs the container `ollama-bench` (docs/benchmarks/README.md, "Local Ollama"). Settings are those
of `docs/benchmarks/page-readers.md`, "#366". Writes `vlm-<model>-<prompt>.jsonl` in the format
`vlm_score.py` and `invented_text.py` read; pages already in that file are skipped. The model is
loaded by a request of its own first, so a page's `seconds` is that of a loaded model.

`peak_vram_mib` is the card's memory in use (`nvidia-smi`), `peak_container_mib` that of the
container (`docker stats`), both sampled while the request runs. `--mode` records the laptop's
power mode beside every timing. Every row also carries `hardware`, read when the run starts: the
kind of machine, processor, card, memory, the memory Docker offers, the processor cap, and the
text of `--power` (the clock cap and vendor mode as the caller read them). `peak_graphics_mhz`,
sampled with each page, shows the clock the card really reached.

`--max-pixels` shrinks a larger page before it is sent (bicubic, both sides multiples of 28, PNG),
the image limit of the Kaggle screen (`reader_config.json`); without it the JPEG is sent unchanged.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import math
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

from PIL import Image

URL = "http://127.0.0.1:11434"
CONTAINER = "ollama-bench"
OPTIONS = {"temperature": 0, "num_predict": 3000, "num_ctx": 8192}
CONFIG = Path(__file__).parent / "reader_config.json"
# "vi-2560" of the Qwen2.5-VL screen: git show 3180e12:experiments/pages/reader_config.json
VIETNAMESE = (
    "Chép lại nguyên văn toàn bộ chữ trên trang này theo thứ tự đọc. Giữ đúng chính tả và dấu "
    "như trong ảnh. Chỉ in ra bản chép, không thêm gì."
)


def prompt_text(model: str, which: str) -> str:
    if which == "en":
        return str(json.loads(CONFIG.read_text(encoding="utf-8"))["configs"][0]["prompt"])
    return "Text Recognition:" if model.startswith("glm-ocr") else VIETNAMESE


def call(path: str, body: dict | None = None, timeout: float = 900) -> dict:
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(URL + path, data, {"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read())


def output(*command: str) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def card_mib() -> float:
    return float(output("nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"))


def container_mib() -> float:
    used = output("docker", "stats", "--no-stream", "--format", "{{.MemUsage}}", CONTAINER)
    used = used.split("/")[0].strip()
    for unit, factor in (("GiB", 1024.0), ("MiB", 1.0), ("KiB", 1 / 1024)):
        if used.endswith(unit):
            return float(used.removesuffix(unit)) * factor
    return float(used.removesuffix("B")) / 1024**2


def fit(image: bytes, max_pixels: int) -> bytes:
    """The image unchanged, or shrunk to at most `max_pixels` as a PNG."""
    page = Image.open(io.BytesIO(image))
    width, height = page.size
    if width * height <= max_pixels:
        return image
    scale = math.sqrt(max_pixels / (width * height))
    size = (int(width * scale) // 28 * 28, int(height * scale) // 28 * 28)
    shrunk = io.BytesIO()
    page.convert("RGB").resize(size, Image.Resampling.BICUBIC).save(shrunk, "PNG")
    return shrunk.getvalue()


def powershell(command: str) -> str:
    return output("powershell", "-NoProfile", "-Command", command)


def hardware(power: str) -> dict:
    """The machine the run is on (Windows), without its name."""
    card = output("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader")
    throttle = output("powercfg", "/query", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX")
    percents = [int(x, 16) for x in re.findall(r"0x[0-9a-f]{8}", throttle)]
    battery = powershell("@(Get-CimInstance Win32_Battery).Count")
    return {
        "machine": "laptop" if int(battery) else "desktop",
        "processor": powershell("(Get-CimInstance Win32_Processor).Name"),
        "card": card,
        "memory_gib": round(
            int(powershell("(Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory")) / 1024**3,
            1,
        ),
        "docker_memory_gib": round(
            int(output("docker", "info", "--format", "{{.MemTotal}}")) / 1024**3, 1
        ),
        # The last two indices powercfg prints are the current AC and DC values.
        "processor_max_percent_ac": percents[-2],
        "power": power,
    }


def graphics_mhz() -> float:
    return float(
        output("nvidia-smi", "--query-gpu=clocks.current.graphics", "--format=csv,noheader,nounits")
    )


class Peak:
    """The highest value `read` returns while the block runs."""

    def __init__(self, read: Callable[[], float], every: float) -> None:
        self.read, self.every, self.value = read, every, 0.0
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.sample, daemon=True)

    def sample(self) -> None:
        while True:
            self.value = max(self.value, self.read())
            if self.done.wait(self.every):
                return

    def __enter__(self) -> Peak:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.done.set()
        self.thread.join()


def load(model: str) -> dict:
    """Load the model with the run's context size, and report where it sits."""
    start = time.time()
    call("/api/generate", {"model": model, "options": OPTIONS, "keep_alive": "15m"})
    seconds = round(time.time() - start, 2)
    loaded = next(m for m in call("/api/ps")["models"] if m["name"].startswith(model))
    return {
        "load_seconds": seconds,
        "size_mib": round(loaded["size"] / 1024**2),
        "size_vram_mib": round(loaded["size_vram"] / 1024**2),
        "context": loaded.get("context_length"),
        "digest": loaded["digest"][:12],
    }


def read_page(model: str, prompt: str, image: bytes) -> dict:
    body = {
        "model": model,
        "messages": [
            {"role": "user", "content": prompt, "images": [base64.b64encode(image).decode()]}
        ],
        "options": OPTIONS,
        "think": False,
        "stream": False,
        "keep_alive": "15m",
    }
    start = time.time()
    try:
        with (
            Peak(card_mib, 0.5) as card,
            Peak(container_mib, 1.0) as container,
            Peak(graphics_mhz, 0.5) as clock,
        ):
            reply = call("/api/chat", body)
    except urllib.error.HTTPError as error:
        return {"error": f"HTTP {error.code}: {error.read().decode(errors='replace')[:500]}"}
    except (urllib.error.URLError, TimeoutError) as error:
        return {"error": str(error)}
    return {
        "text": reply["message"]["content"],
        "thinking_chars": len(reply["message"].get("thinking", "")),
        "seconds": round(time.time() - start, 2),
        "hit_limit": reply.get("done_reason") == "length",
        "prompt_tokens": reply.get("prompt_eval_count"),
        "output_tokens": reply.get("eval_count"),
        "peak_vram_mib": card.value,
        "peak_container_mib": round(container.value),
        "peak_graphics_mhz": round(clock.value),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("pages", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--model", required=True)
    parser.add_argument("--prompt", required=True, choices=("en", "alt"))
    parser.add_argument("--mode", required=True, choices=("game", "night"))
    parser.add_argument("--power", default="not given")
    parser.add_argument("--max-pixels", type=int)
    parser.add_argument("--set", default="dev", choices=("dev", "heldout"))
    parser.add_argument("--ids", nargs="*")
    args = parser.parse_args()

    manifest = (args.pages / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ids = [m["id"] for m in map(json.loads, manifest) if m["set"] == args.set]
    if args.ids:
        ids = [i for i in ids if i in args.ids]
    args.out.mkdir(parents=True, exist_ok=True)
    path = args.out / f"vlm-{args.model.replace(':', '-')}-{args.prompt}.jsonl"
    done = set()
    if path.exists():
        done = {json.loads(line)["id"] for line in path.read_text(encoding="utf-8").splitlines()}

    loaded = load(args.model)
    version = call("/api/version")["version"]
    print(args.model, args.prompt, args.mode, "ollama", version, json.dumps(loaded), flush=True)
    prompt = prompt_text(args.model, args.prompt)
    machine = hardware(args.power)
    print(json.dumps(machine), flush=True)
    for page in ids:
        if page in done:
            continue
        image = (args.pages / "images" / f"{page}.jpg").read_bytes()
        if args.max_pixels:
            image = fit(image, args.max_pixels)
        result = read_page(args.model, prompt, image)
        row = {"id": page, "set": args.set, "mode": args.mode, "ollama": version}
        row |= loaded | result | {"max_pixels": args.max_pixels, "hardware": machine}
        with path.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row, ensure_ascii=False) + "\n")
        shown = {k: v for k, v in result.items() if k != "text"}
        print(page, json.dumps(shown), f"chars={len(result.get('text', ''))}", flush=True)


if __name__ == "__main__":
    main()

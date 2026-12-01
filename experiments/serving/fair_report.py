"""Apply the pre-registered rule of #339 to the results of the `fair` kernel.

    python experiments/serving/fair_report.py <results folder>

Prints, for each pair of arms (quantized weights, 16-bit weights) and each level, the validity
checks, one Markdown row per metric with its verdict, and the descriptive figures. The rule is
fixed in docs/benchmarks/vllm-concurrency.md. Standard library only, besides `measure.py`.
"""

import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import percentile

PAIRS = (("vllm-awq", "ollama-q4km"), ("vllm-fp16", "ollama-fp16"))
LEVELS = (1, 4, 16)
ROUNDS = (1, 2, 3)
MAX_CACHED_SHARE = 0.02
LENGTH_TOLERANCE = 0.1
MIN_MATCHED = 50
MIN_GAP = 0.2
# name, key, whether a higher value is better
METRICS = (
    ("Time to first token p50, s", "ttft_p50", False),
    ("Time to first token p95, s", "ttft_p95", False),
    ("Total latency p50, s (matched lengths)", "total_p50", False),
    ("Total latency p95, s (matched lengths)", "total_p95", False),
    ("Decode tokens/s per request, median", "decode_p50", True),
    ("Aggregate output tokens/s", "aggregate", True),
)

Records = dict[int, dict[str, Any]]  # prompt index -> record of one arm, round and level


def verdict(
    a: list[float], b: list[float], higher_is_better: bool, name_a: str, name_b: str
) -> str:
    """The arms differ when every round of one lies beyond every round of the other and the
    medians differ by at least MIN_GAP of the larger one."""
    med_a, med_b = statistics.median(a), statistics.median(b)
    hi = max(med_a, med_b)
    separated = min(a) > max(b) or min(b) > max(a)
    if not separated or hi <= 0 or (hi - min(med_a, med_b)) / hi < MIN_GAP:
        return "no clear difference"
    return f"{name_a if (med_a > med_b) == higher_is_better else name_b} better"


def matched(a: Records, b: Records) -> list[int]:
    """Prompts both arms answered with output lengths within LENGTH_TOLERANCE of the longer one."""
    out = []
    for i in sorted(set(a) & set(b)):
        if a[i]["error"] or b[i]["error"]:
            continue
        n_a, n_b = a[i]["output_tokens"], b[i]["output_tokens"]
        if abs(n_a - n_b) <= LENGTH_TOLERANCE * max(n_a, n_b):
            out.append(i)
    return out


def round_figures(records: Records, same: list[int], aggregate: float) -> dict[str, Any]:
    ok = [r for r in records.values() if not r["error"]]
    ttft = [r["t_first_token"] for r in ok]
    total = [records[i]["t_total"] for i in same]
    return {
        "ttft_p50": percentile(ttft, 50),
        "ttft_p95": percentile(ttft, 95),
        "total_p50": percentile(total, 50) if len(same) >= MIN_MATCHED else None,
        "total_p95": percentile(total, 95) if len(same) >= MIN_MATCHED else None,
        "decode_p50": percentile([r["decode_tps"] for r in ok if "decode_tps" in r], 50),
        "aggregate": aggregate,
        "all_total_p50": percentile([r["t_total"] for r in ok], 50),
        "all_total_p95": percentile([r["t_total"] for r in ok], 95),
    }


def invalid_reasons(a: Records, b: Records, name_a: str, name_b: str) -> list[str]:
    reasons = []
    for name, records in ((name_a, a), (name_b, b)):
        errors = sum(r["error"] for r in records.values())
        if errors:
            reasons.append(f"{name}: {errors} failed requests")
        prompt = sum(r.get("prompt_tokens") or 0 for r in records.values())
        cached = sum(r.get("cached_tokens") or 0 for r in records.values())
        if not prompt:
            reasons.append(f"{name}: no prompt token counts")
        elif cached / prompt > MAX_CACHED_SHARE:
            reasons.append(f"{name}: {cached / prompt:.1%} of prompt tokens came from cache")
    differ = sum(
        a[i].get("prompt_tokens") != b[i].get("prompt_tokens")
        for i in set(a) & set(b)
        if not a[i]["error"] and not b[i]["error"]
    )
    if differ or set(a) != set(b):
        reasons.append(f"the arms did not get the same input ({differ} prompts differ in tokens)")
    return reasons


def load(folder: Path, arm: str, rnd: int) -> tuple[dict[int, Records], dict[int, dict[str, Any]]]:
    summary = json.loads((folder / f"{arm}-r{rnd}-summary.json").read_text(encoding="utf-8"))
    records: dict[int, Records] = {}
    for line in (folder / f"{arm}-r{rnd}.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        records.setdefault(rec["concurrency"], {})[rec["index"]] = rec
    return records, {level["concurrency"]: level for level in summary["levels"]}


def fmt(values: list[float]) -> str:
    if any(v is None for v in values):
        return "-"
    med = statistics.median(values)
    digits = 2 if med < 20 else 1
    return f"{med:.{digits}f} ({min(values):.{digits}f}-{max(values):.{digits}f})"


def report_pair(folder: Path, name_a: str, name_b: str) -> list[str]:
    data = {(n, r): load(folder, n, r) for n in (name_a, name_b) for r in ROUNDS}
    lines = [
        f"### {name_a} against {name_b}",
        "",
        f"| In flight | Metric (median of 3 rounds, range) | {name_a} | {name_b} | Verdict |",
        "|---|---|---|---|---|",
    ]
    notes: list[str] = []
    for level in LEVELS:
        figures: dict[str, list[dict[str, Any]]] = {name_a: [], name_b: []}
        reasons: list[str] = []
        counts = []
        for r in ROUNDS:
            a, b = data[name_a, r][0][level], data[name_b, r][0][level]
            reasons += [f"round {r}: {x}" for x in invalid_reasons(a, b, name_a, name_b)]
            same = matched(a, b)
            counts.append(len(same))
            for name, records in ((name_a, a), (name_b, b)):
                aggregate = data[name, r][1][level]["aggregate_tps"]
                figures[name].append(round_figures(records, same, aggregate))
        for title, key, higher in METRICS:
            a_values = [f[key] for f in figures[name_a]]
            b_values = [f[key] for f in figures[name_b]]
            if any(v is None for v in a_values + b_values):
                missing = "not measured: too few matched or no answers"
                lines.append(f"| {level} | {title} | - | - | {missing} |")
                continue
            result = "invalid" if reasons else verdict(a_values, b_values, higher, name_a, name_b)
            lines.append(f"| {level} | {title} | {fmt(a_values)} | {fmt(b_values)} | {result} |")
        for title, key in (("all p50", "all_total_p50"), ("all p95", "all_total_p95")):
            lines.append(
                f"| {level} | Total latency {title}, s | {fmt([f[key] for f in figures[name_a]])} "
                f"| {fmt([f[key] for f in figures[name_b]])} | descriptive |"
            )
        for key, title in (
            ("output_tokens", "Output tokens per round"),
            ("peak_vram_mib", "Peak GPU memory, MiB"),
        ):
            cells = [
                ", ".join(str(data[n, r][1][level][key]) for r in ROUNDS) for n in (name_a, name_b)
            ]
            lines.append(f"| {level} | {title} | {cells[0]} | {cells[1]} | descriptive |")
        notes.append(f"{level} in flight: matched requests per round {counts}")
        notes += [f"{level} in flight, INVALID: {x}" for x in reasons]
    return [*lines, "", *[f"- {n}" for n in notes], ""]


def main() -> None:
    folder = Path(sys.argv[1])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for name_a, name_b in PAIRS:
        print("\n".join(report_pair(folder, name_a, name_b)))


if __name__ == "__main__":
    main()

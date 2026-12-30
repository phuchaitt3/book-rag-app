"""Apply the pre-registered rule of #339 to the results of the `fair` kernel.

    python experiments/serving/fair_report.py <results folder>

Prints, for each pair of arms (quantized weights, 16-bit weights) and each level, the validity
checks, one Markdown row per metric with its verdict, and the descriptive figures. The rule is
fixed in docs/benchmarks/vllm-concurrency-history.md ("Notes before the full run", notes 3 to 6):

- one full round (run 1) of all four arms; the decision cell (quantized pair, 16 in flight) has two
  more runs (2 and 3), each with a restarted server, which give the noise;
- a metric differs when the 95% bootstrap intervals do not overlap, the gap is at least MIN_GAP of
  the larger value, and the gap exceeds NOISE_FACTOR times the noise (the range of the decision
  cell's runs relative to their median, the larger of the two arms'); aggregate output tokens/s has
  no per-request interval, so its interval is the range of the runs there are (one run: a point);
- a pair and level is invalid if a request fails, a request has more cached tokens than the
  system-prompt prefix plus one cache block (the prefix comes from the probe), the probe's controls
  fail, or the arms did not get the same input.

Only the decision cell's aggregate row decides; every other verdict is exploratory. Standard
library only, besides `measure.py`.
"""

import json
import statistics
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import bootstrap_ci, percentile

DECISION = ("vllm-awq", "ollama-q4km")
PAIRS = (DECISION, ("vllm-fp16", "ollama-fp16"))
LEVELS = (1, 4, 16)
DECISION_LEVEL = 16
RUNS = (1, 2, 3)
BLOCK = 16  # tokens per cache block (vLLM's default); the allowance above the shared prefix
LENGTH_TOLERANCE = 0.1
MIN_MATCHED = 50
MIN_GAP = 0.2
NOISE_FACTOR = 2
REPEAT_CACHED_SHARE = 0.9  # the probe's same-prompt-twice control must cache at least this share
# name, key, whether a higher value is better
METRICS = (
    ("Time to first token p50, s", "ttft_p50", False),
    ("Time to first token p95, s", "ttft_p95", False),
    ("Total latency p50, s (matched lengths)", "total_p50", False),
    ("Total latency p95, s (matched lengths)", "total_p95", False),
    ("Decode tokens/s per request, median", "decode_p50", True),
    ("Aggregate output tokens/s", "aggregate", True),
)

Records = dict[int, dict[str, Any]]  # prompt index -> record of one arm, run and level
Fig = tuple[float, float, float]  # value, interval low, interval high


def verdict(
    a: Fig, b: Fig, higher_is_better: bool, name_a: str, name_b: str, noise: float | None
) -> str:
    """The arms differ when the intervals are apart, the gap is at least MIN_GAP of the larger
    value and the gap exceeds NOISE_FACTOR times the noise."""
    hi = max(a[0], b[0])
    if hi <= 0:
        return "no clear difference"
    gap = abs(a[0] - b[0]) / hi
    if not (a[1] > b[2] or b[1] > a[2]) or gap < MIN_GAP:
        return "no clear difference"
    if noise is None:
        return "no clear difference (no noise estimate)"
    if gap <= NOISE_FACTOR * noise:
        return "no clear difference (gap within twice the noise)"
    return f"{name_a if (a[0] > b[0]) == higher_is_better else name_b} better"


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


def per_request(values: list[float], p: float) -> Fig | None:
    interval = bootstrap_ci(values, p, resamples=2_000)
    value = percentile(values, p)
    if interval is None or value is None or interval[0] is None or interval[1] is None:
        return None
    return value, interval[0], interval[1]


def point(value: float | None) -> Fig | None:
    return None if value is None else (value, value, value)


def figures(records: Records, same: list[int]) -> dict[str, Fig | None]:
    """The per-request metrics of one arm, run and level, each with its bootstrap interval."""
    ok = [r for r in records.values() if not r["error"]]
    enough = len(same) >= MIN_MATCHED
    total = [records[i]["t_total"] for i in same]
    return {
        "ttft_p50": per_request([r["t_first_token"] for r in ok], 50),
        "ttft_p95": per_request([r["t_first_token"] for r in ok], 95),
        "total_p50": per_request(total, 50) if enough else None,
        "total_p95": per_request(total, 95) if enough else None,
        "decode_p50": per_request([r["decode_tps"] for r in ok if "decode_tps" in r], 50),
        "all_total_p50": point(percentile([r["t_total"] for r in ok], 50)),
        "all_total_p95": point(percentile([r["t_total"] for r in ok], 95)),
    }


def probe_check(folder: Path, arm: str) -> tuple[int | None, list[str]]:
    """The cache limit (system-prompt tokens plus one block) from the arm's probe, and the reasons
    the probe's controls failed."""
    path = folder / f"{arm}-probe.json"
    if not path.exists():
        return None, [f"{arm}: no probe file"]
    rows = {r["kind"]: r for r in json.loads(path.read_text(encoding="utf-8"))}
    reasons = [f"{arm}: probe request {k} failed" for k, r in rows.items() if r.get("error")]
    prefix = (rows.get("prefix") or {}).get("prompt_tokens")
    limit = prefix + BLOCK if prefix else None
    if limit is None:
        reasons.append(f"{arm}: the probe has no system-prompt token count")
    again = rows.get("repeat-2") or {}
    if not again.get("prompt_tokens") or (again.get("cached_tokens") or 0) < (
        REPEAT_CACHED_SHARE * again["prompt_tokens"]
    ):
        reasons.append(f"{arm}: the same prompt twice was not cached (control failed)")
    for kind in ("unique-1", "unique-2"):
        cached = (rows.get(kind) or {}).get("cached_tokens") or 0
        if limit is not None and cached > limit:
            reasons.append(f"{arm}: probe {kind} cached {cached} tokens, limit {limit}")
    low, high = rows.get("penalty-1.0"), rows.get("penalty-1.8")
    if low and high and low.get("text") == high.get("text"):
        reasons.append(f"{arm}: the penalty field changed nothing (not honoured)")
    return limit, reasons


def invalid_reasons(
    a: Records, b: Records, name_a: str, name_b: str, limits: dict[str, int | None]
) -> list[str]:
    reasons = []
    for name, records in ((name_a, a), (name_b, b)):
        errors = sum(r["error"] for r in records.values())
        if errors:
            reasons.append(f"{name}: {errors} failed requests")
        if not sum(r.get("prompt_tokens") or 0 for r in records.values()):
            reasons.append(f"{name}: no prompt token counts")
        limit = limits.get(name)
        if limit is not None:
            over = max((r.get("cached_tokens") or 0 for r in records.values()), default=0)
            if over > limit:
                reasons.append(f"{name}: a request had {over} cached tokens, limit {limit}")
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


def cell(folder: Path, arm: str, rnd: int, level: int) -> tuple[Records, dict[str, Any]] | None:
    """One arm, run and level, or None when that run or level was not made."""
    if not (folder / f"{arm}-r{rnd}-summary.json").exists():
        return None
    records, summaries = load(folder, arm, rnd)
    if level not in records or level not in summaries:
        return None
    return records[level], summaries[level]


def runs_at(folder: Path, pair: tuple[str, str], level: int) -> list[int]:
    return [r for r in RUNS if all(cell(folder, n, r, level) for n in pair)]


def run_figures(folder: Path, pair: tuple[str, str], rnd: int, level: int) -> list[dict]:
    """For both arms of `pair`: the figures of one run, with the aggregate as a point."""
    a, b = (cell(folder, n, rnd, level) for n in pair)
    assert a and b
    same = matched(a[0], b[0])
    out = []
    for records, summary in (a, b):
        figs: dict[str, Any] = figures(records, same)
        figs["aggregate"] = point(summary["aggregate_tps"])
        out.append(figs)
    return out


def noise_estimate(folder: Path) -> tuple[tuple[str, str] | None, int, dict[str, float]]:
    """The pair whose decision cell has at least two runs (the quantized pair first, the 16-bit
    pair as the fallback), the number of runs, and per metric the larger of the two arms' ranges
    relative to their median."""
    for pair in PAIRS:
        runs = runs_at(folder, pair, DECISION_LEVEL)
        if len(runs) < 2:
            continue
        per_run = [run_figures(folder, pair, r, DECISION_LEVEL) for r in runs]
        noise: dict[str, float] = {}
        for _, key, _ in METRICS:
            spread = []
            for side in (0, 1):
                values = [run[side][key][0] for run in per_run if run[side][key] is not None]
                med = statistics.median(values) if values else 0
                if len(values) >= 2 and med > 0:
                    spread.append((max(values) - min(values)) / med)
            if spread:
                noise[key] = max(spread)
        return pair, len(runs), noise
    return None, 0, {}


def fmt(fig: Fig | None) -> str:
    if fig is None:
        return "-"
    digits = 2 if fig[0] < 20 else 1
    if fig[1] == fig[2] == fig[0]:
        return f"{fig[0]:.{digits}f}"
    return f"{fig[0]:.{digits}f} [{fig[1]:.{digits}f} to {fig[2]:.{digits}f}]"


def aggregate_fig(values: list[float]) -> Fig:
    return statistics.median(values), min(values), max(values)


def report_pair(
    folder: Path, name_a: str, name_b: str, noise: dict[str, float] | None = None
) -> list[str]:
    pair = (name_a, name_b)
    noise = noise or {}
    probes = {n: probe_check(folder, n) for n in pair}
    limits = {n: probes[n][0] for n in pair}
    lines = [
        f"### {name_a} against {name_b}",
        "",
        f"| In flight | Metric (run 1, 95% interval; aggregate: median and range of runs) "
        f"| {name_a} | {name_b} | Verdict |",
        "|---|---|---|---|---|",
    ]
    notes: list[str] = []
    for n in pair:
        notes += [f"INVALID (probe): {x}" for x in probes[n][1]]
    for level in LEVELS:
        runs = runs_at(folder, pair, level)
        if 1 not in runs:
            missing = [n for n in pair if not cell(folder, n, 1, level)]
            lines.append(
                f"| {level} | all | - | - | not measured: no results for {', '.join(missing)} |"
            )
            continue
        reasons = [f"probe: {x}" for n in pair for x in probes[n][1]]
        aggregates: list[list[float]] = [[], []]
        for r in runs:
            a, b = (cell(folder, n, r, level) for n in pair)
            assert a and b
            reasons += [
                f"run {r}: {x}" for x in invalid_reasons(a[0], b[0], name_a, name_b, limits)
            ]
            for side, got in enumerate((a, b)):
                if got[1]["aggregate_tps"] is not None:
                    aggregates[side].append(got[1]["aggregate_tps"])
        figs = run_figures(folder, pair, 1, level)
        figs[0]["aggregate"] = aggregate_fig(aggregates[0]) if aggregates[0] else None
        figs[1]["aggregate"] = aggregate_fig(aggregates[1]) if aggregates[1] else None
        decisive = pair == DECISION and level == DECISION_LEVEL
        for title, key, higher in METRICS:
            fa, fb = figs[0][key], figs[1][key]
            if fa is None or fb is None:
                lines.append(
                    f"| {level} | {title} | {fmt(fa)} | {fmt(fb)} "
                    "| not measured: too few matched or no answers |"
                )
                continue
            result = (
                "invalid" if reasons else verdict(fa, fb, higher, name_a, name_b, noise.get(key))
            )
            if key == "aggregate" and decisive:
                result = f"**DECISION: {result}**"
            else:
                result = f"exploratory: {result}"
            lines.append(f"| {level} | {title} | {fmt(fa)} | {fmt(fb)} | {result} |")
        for title, key in (("all p50", "all_total_p50"), ("all p95", "all_total_p95")):
            lines.append(
                f"| {level} | Total latency {title}, s | {fmt(figs[0][key])} "
                f"| {fmt(figs[1][key])} | descriptive |"
            )
        a1, b1 = cell(folder, name_a, 1, level), cell(folder, name_b, 1, level)
        assert a1 and b1
        for title, rows in (
            ("Output tokens", [x[1]["output_tokens"] for x in (a1, b1)]),
            ("Peak GPU memory, MiB", [x[1]["peak_vram_mib"] for x in (a1, b1)]),
            (
                "Mean output tokens per request",
                [
                    round(
                        sum(r["output_tokens"] for r in x[0].values() if not r["error"])
                        / max(1, sum(not r["error"] for r in x[0].values())),
                        1,
                    )
                    for x in (a1, b1)
                ],
            ),
        ):
            lines.append(f"| {level} | {title} | {rows[0]} | {rows[1]} | descriptive |")
        notes.append(
            f"{level} in flight: runs {runs}; matched requests in run 1 "
            f"{len(matched(a1[0], b1[0]))}"
        )
        notes += [f"{level} in flight, INVALID: {x}" for x in reasons]
    return [*lines, "", *[f"- {n}" for n in notes], ""]


def main() -> None:
    folder = Path(sys.argv[1])
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    pair, runs, noise = noise_estimate(folder)
    print("Only the decision row decides (quantized pair, 16 in flight, aggregate output")
    print("tokens/s); every other verdict is exploratory (note 6 of the pre-registration).\n")
    if pair is None:
        print("Noise: not measured (no pair has two runs of the decision cell).\n")
    else:
        print(f"Noise from {runs} runs of {pair[0]} / {pair[1]} at {DECISION_LEVEL} in flight")
        print("(range relative to the median, larger of the two arms):")
        for title, key, _ in METRICS:
            if key in noise:
                print(f"- {title}: {noise[key]:.1%}")
        print()
    for name_a, name_b in PAIRS:
        print("\n".join(report_pair(folder, name_a, name_b, noise)))


if __name__ == "__main__":
    main()

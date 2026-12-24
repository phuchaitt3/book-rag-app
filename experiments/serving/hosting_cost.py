"""Cost of answering with a vendor or on a rented graphics card (#498). Arithmetic only.

Reads the measured runs in `results/` and the prices below (vendors' own pages, 2026-12-24) and
prints the tables of docs/benchmarks/llm-hosting-cost.md. No network, no model:

    uv run python experiments/serving/hosting_cost.py
"""

import json
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
PROMPT_TOKENS = 3014  # mean of the 208 prompts, counted by the Qwen tokenizer
ANSWER_TOKENS = 45  # mean of the 0.5B run at one request in flight
ANSWER_CAP = 512  # the app's max_tokens

# USD per million tokens: input, output.
VENDORS = {
    "Claude Haiku 5.5": (0.10, 0.50),
    "OpenAI gpt-6-luna": (0.10, 0.50),
    "Gemini 3.5 Flash-Lite": (0.30, 2.50),
    "DeepInfra Llama 3.1 8B Turbo": (0.02, 0.04),
}
# USD per hour; processor and memory are billed on top by Modal.
CARDS = {"T4 (Modal)": 0.000150 * 3600, "A5000 (RunPod)": 0.27}
RUNS = {
    "0.5B, Ollama": "fair-full-ollama-q4km-r1",
    "3B, Ollama": "concurrency-ollama-q4km",
    "3B, vLLM": "concurrency-vllm-awq",
}


def vendor_cost(prices: tuple[float, float], prompt: float, answer: float) -> float:
    """USD per 1,000 questions."""
    return (prompt * prices[0] + answer * prices[1]) / 1000


def main() -> None:
    print("Vendor: USD per 1,000 questions; questions per hour at which a card costs the same")
    cases = [
        ("measured answer", 1.0, ANSWER_TOKENS),
        ("512-token answer", 1.0, ANSWER_CAP),
        ("vendor counts 1.5x the tokens", 1.5, ANSWER_TOKENS * 1.5),
    ]
    for case, scale, answer in cases:
        for name, prices in VENDORS.items():
            cost = vendor_cost(prices, PROMPT_TOKENS * scale, answer)
            hourly = [f"{card} {usd / cost * 1000:,.0f}/h" for card, usd in CARDS.items()]
            print(f"  {case:30} {name:29} {cost:.3f}  " + "  ".join(hourly))

    print("One T4: questions per hour, and USD per 1,000 questions if it is never idle")
    for name, run in RUNS.items():
        summary = json.loads((RESULTS / f"{run}-summary.json").read_text(encoding="utf-8"))
        for level in summary["levels"]:
            per_hour = level["requests"] / level["wall_s"] * 3600
            cost = CARDS["T4 (Modal)"] / per_hour * 1000
            print(
                f"  {name:13} {level['concurrency']:3} in flight {per_hour:7,.0f}/h  "
                f"{cost:.3f}  p95 {level['t_total']['p95']:.1f} s"
            )

    print("USD per month (30 days): vendor at Haiku 5.5 prices, T4 rented all day")
    haiku = vendor_cost(VENDORS["Claude Haiku 5.5"], PROMPT_TOKENS, ANSWER_TOKENS)
    for per_day in (100, 1_000, 10_000, 40_000, 100_000):
        vendor = per_day * 30 / 1000 * haiku
        print(f"  {per_day:8,}/day  {vendor:7.2f}  {CARDS['T4 (Modal)'] * 24 * 30:7.2f}")


if __name__ == "__main__":
    main()

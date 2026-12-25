"""Step C of #512: did readers ask in waves, and how many answers began late?

    python waves.py ROUND_1_DIR ROUND_2_DIR > results/steps/fast-waves.json

Each folder holds the artifacts of one run, as `gh run download <run> -p 'scaling-fast-*'` saves
them. The raw logs are not in git, so the figures are kept in the file above.
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

ROW = re.compile(r'msg="(\w+),(\d+)(?:,([\d.]+))?')
JUMP_S = 45  # the jump begins after a 15 s rise and 30 s at the low level
LATE_MS = 1000


def summary(log: Path) -> dict:
    start, chats = 0, []
    for line in log.read_text(encoding="utf-8").splitlines():
        if not (m := ROW.search(line)):
            continue
        if m[1] == "start":
            start = int(m[2])
        elif m[1] == "chat":
            chats.append(((int(m[2]) - start) / 1000 - JUMP_S, float(m[3])))
    seen = Counter(int(s) for s, _ in chats)
    per_s = [seen[s] for s in range(15, 180)]  # the 165 s at full load
    mean = sum(per_s) / len(per_s)
    spread = sum((x - mean) ** 2 for x in per_s)
    # How alike the counts are to those 8 to 17 s earlier; near 0 without waves, near 1 with.
    alike = {
        lag: sum((a - mean) * (b - mean) for a, b in zip(per_s, per_s[lag:], strict=False)) / spread
        for lag in range(8, 18)
    }
    waits = [ms for s, ms in chats if s >= 0]
    return {
        "questions_per_s_mean": round(mean, 1),
        "questions_per_s_max": max(per_s),
        "repeats_after_s": max(alike, key=lambda lag: alike[lag]),
        "repeat_strength": round(max(alike.values()), 2),
        "questions_after_jump": len(waits),
        "began_after_1_s": sum(ms > LATE_MS for ms in waits),
        "longest_wait_s": round(max(waits) / 1000, 1),
    }


def main() -> None:
    out = {
        name: {
            f"job {job}": {
                log.stem: summary(log)
                for log in sorted((Path(folder) / f"scaling-fast-{job}" / "raw").glob("*.log"))
            }
            for job in (1, 2, 3)
        }
        for name, folder in zip(("equal pauses", "random pauses"), sys.argv[1:3], strict=True)
    }
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()

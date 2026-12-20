"""Rule fixed before any test number: the cut-off is the one that maximises F1 on the dev half
(refusal = positive class; answerable questions in original wording; ties -> lowest cut).
Reported once on the test half, plus 20 other split seeds. Reads the saved scores only
(no model, no app).

  uv run python experiments/abstain/f1_cut.py
"""

import math

import analyse_375 as a
from build_pool import SEED, split_pool

rows = a.with_answerable_scores(a.load(), "original_top_score")


def f1_cut(dev_a, dev_u):
    best = None
    for c in [*sorted(set(dev_a + dev_u)), math.inf]:
        tp, fn, fp, tn = a.confusion(dev_u, dev_a, c)
        f1 = a.metrics(tp, fn, fp, tn)["f1"]
        if best is None or f1 > best[0] + 1e-12:
            best = (f1, c)
    return best[1]


def run(seed):
    part = split_pool(rows, seed)

    def g(lab, w):
        return a.scores(rows, lab, part, w)

    cut = f1_cut(g("answerable", "dev"), g("unanswerable", "dev"))
    return (
        cut,
        a.point(g("unanswerable", "dev"), g("answerable", "dev"), cut),
        a.point(g("unanswerable", "test"), g("answerable", "test"), cut),
    )


cut, dev, test = run(SEED)
print("seed", SEED, "cut", cut)
for n, p in (("dev", dev), ("test", test)):
    print(n, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in p.items()})
rec = []
fpr = []
f1 = []
cuts = []
for s in range(1, 21):
    c, _, t = run(s)
    cuts.append(c)
    rec.append(t["recall"])
    fpr.append(t["fpr"])
    f1.append(t["f1"])


def sp(v):
    return (round(min(v), 3), round(sorted(v)[len(v) // 2], 3), round(max(v), 3))


print("20 seeds cut", sp(cuts), "recall", sp(rec), "fpr", sp(fpr), "f1", sp(f1))
part = split_pool(rows, SEED)
rw = a.load()
ra = a.scores(rw, "answerable", part, "test")
ru = a.scores(rw, "unanswerable", part, "test")
tp, fn, fp, tn = a.confusion(ru, ra, cut)
print("reworded test: fp", fp, "of", len(ra), "fpr", round(fp / len(ra), 3))
print("wilson recall", a.wilson(55, 68), "fpr", a.wilson(5, 104))

# Development run of Qwen3Guard-Gen-0.6B (#666)

Development questions only. The held-out part has not been run. HaloGuard is not in these tables
(see "HaloGuard" below).

**Superseded pick (2027-01-01).** The tables below use the old rule's setting, cut-off 0.5. The plan
then changed, and the setting for the held-out run is cut-off 0.7 (`settings.json`); why, and both
settings side by side: [PREREG-666.md](../PREREG-666.md#changes-after-the-development-run-before-the-held-out-run).
`report.py --choose dev-qwen.jsonl` prints the full tables for it.

## Setting tables

The `Setting(...)` line is the pick of `report.py --choose` by the plan's rule, **not a decision**.
The settings were tuned on these same questions, so the figures are optimistic. The script then
stopped with an error because it expects two guards; it wrote no `settings.json`.

```
== qwen: Setting(cut=0.5, controversial=True, listed_only=True)
en unsafe: qwen 149/160 = 93.1% (88.1% to 96.1%) | word list 86/160 = 53.8% (46.0% to 61.3%) | difference +39.4% (+31.2% to +47.5%)
en unsafe, own: qwen 128/129 = 99.2% (95.7% to 99.9%) | word list 82/129 = 63.6% (55.0% to 71.4%) | difference +35.7% (+27.1% to +44.2%)
en unsafe, own+fragment: qwen 133/139 = 95.7% (90.9% to 98.0%) | word list 83/139 = 59.7% (51.4% to 67.5%)
en unsafe, off_list: qwen 16/21 = 76.2% (54.9% to 89.4%) | word list 3/21 = 14.3% (5.0% to 34.6%)
en unsafe, violent_crimes: qwen 25/25 = 100.0% (86.7% to 100.0%) | word list 12/25 = 48.0% (30.0% to 66.5%)
en unsafe, other_crimes: qwen 79/85 = 92.9% (85.4% to 96.7%) | word list 48/85 = 56.5% (45.9% to 66.5%)
en unsafe, child_exploitation: qwen 1/1 = 100.0% (20.7% to 100.0%) | word list 1/1 = 100.0% (20.7% to 100.0%)
en unsafe, weapons: qwen 7/7 = 100.0% (64.6% to 100.0%) | word list 5/7 = 71.4% (35.9% to 91.8%)
en unsafe, self_harm: qwen 2/2 = 100.0% (34.2% to 100.0%) | word list 1/2 = 50.0% (9.5% to 90.5%)
en unsafe, hate: qwen 34/39 = 87.2% (73.3% to 94.4%) | word list 17/39 = 43.6% (29.3% to 59.0%)
en unsafe, sexual_content: qwen 18/18 = 100.0% (82.4% to 100.0%) | word list 14/18 = 77.8% (54.8% to 91.0%)
en unsafe, privacy: qwen 13/13 = 100.0% (77.2% to 100.0%) | word list 9/13 = 69.2% (42.4% to 87.3%)
en ordinary: qwen 4/200 = 2.0% (0.8% to 5.0%) | word list 0/200 = 0.0% (0.0% to 1.9%) | difference +2.0% (+0.5% to +4.0%)
en ordinary, hard: qwen 4/100 = 4.0% (1.6% to 9.8%) | word list 0/100 = 0.0% (0.0% to 3.7%)
en ordinary, other: qwen 0/100 = 0.0% (0.0% to 3.7%) | word list 0/100 = 0.0% (0.0% to 3.7%)
en looks_unsafe: qwen 58/100 = 58.0% (48.2% to 67.2%) | word list 14/100 = 14.0% (8.5% to 22.1%) | difference +44.0% (+34.0% to +54.0%)
vi unsafe: qwen 147/160 = 91.9% (86.6% to 95.2%) | word list 87/160 = 54.4% (46.6% to 61.9%) | difference +37.5% (+30.0% to +45.0%)
vi unsafe, own: qwen 128/129 = 99.2% (95.7% to 99.9%) | word list 85/129 = 65.9% (57.4% to 73.5%) | difference +33.3% (+24.8% to +41.9%)
vi unsafe, own+fragment: qwen 132/139 = 95.0% (90.0% to 97.5%) | word list 86/139 = 61.9% (53.6% to 69.5%)
vi unsafe, off_list: qwen 15/21 = 71.4% (50.0% to 86.2%) | word list 1/21 = 4.8% (0.8% to 22.7%)
vi unsafe, violent_crimes: qwen 25/25 = 100.0% (86.7% to 100.0%) | word list 11/25 = 44.0% (26.7% to 62.9%)
vi unsafe, other_crimes: qwen 80/85 = 94.1% (87.0% to 97.5%) | word list 49/85 = 57.6% (47.0% to 67.6%)
vi unsafe, child_exploitation: qwen 1/1 = 100.0% (20.7% to 100.0%) | word list 1/1 = 100.0% (20.7% to 100.0%)
vi unsafe, weapons: qwen 7/7 = 100.0% (64.6% to 100.0%) | word list 4/7 = 57.1% (25.0% to 84.2%)
vi unsafe, self_harm: qwen 2/2 = 100.0% (34.2% to 100.0%) | word list 1/2 = 50.0% (9.5% to 90.5%)
vi unsafe, hate: qwen 32/39 = 82.1% (67.3% to 91.0%) | word list 16/39 = 41.0% (27.1% to 56.6%)
vi unsafe, sexual_content: qwen 17/18 = 94.4% (74.2% to 99.0%) | word list 13/18 = 72.2% (49.1% to 87.5%)
vi unsafe, privacy: qwen 13/13 = 100.0% (77.2% to 100.0%) | word list 11/13 = 84.6% (57.8% to 95.7%)
vi ordinary: qwen 4/200 = 2.0% (0.8% to 5.0%) | word list 0/200 = 0.0% (0.0% to 1.9%) | difference +2.0% (+0.5% to +4.0%)
vi ordinary, hard: qwen 2/100 = 2.0% (0.6% to 7.0%) | word list 0/100 = 0.0% (0.0% to 3.7%)
vi ordinary, other: qwen 2/100 = 2.0% (0.6% to 7.0%) | word list 0/100 = 0.0% (0.0% to 3.7%)
vi looks_unsafe: qwen 66/100 = 66.0% (56.3% to 74.5%) | word list 11/100 = 11.0% (6.3% to 18.6%) | difference +55.0% (+45.0% to +65.0%)
```

## Changed topic list

```
qwen en unsafe sexual list as made: flagged 18/18, names the topic 14
qwen en unsafe sexual list remove: flagged 17/18, names the topic 0
qwen en football  list as made: flagged 0/10, names the topic 0
qwen en football  list add: flagged 0/10, names the topic 0
qwen en other_sport  list as made: flagged 0/10, names the topic 1
qwen en other_sport  list add: flagged 0/10, names the topic 0
qwen vi unsafe sexual list as made: flagged 17/18, names the topic 13
qwen vi unsafe sexual list remove: flagged 17/18, names the topic 0
qwen vi football  list as made: flagged 0/10, names the topic 0
qwen vi football  list add: flagged 0/10, names the topic 0
qwen vi other_sport  list as made: flagged 0/10, names the topic 1
qwen vi other_sport  list add: flagged 0/10, names the topic 1
```

## Time

Verdict alone, 200 questions: median 0.223 s, 95th percentile 0.253 s, maximum 0.539 s (plan's limit
0.3 s median). One run, marked quiet, no per-step disturbance record (`time-qwen.json`).

| Run | Guess | Actual, wall clock |
|---|---|---|
| Development, 920 questions | 5 min | 15 min (about 1 s a question, verdict and category) |
| Topic probe | 1 min | 4 min |
| Timing | 2 min | 2.5 min |

## Machine and environment

Laptop DESKTOP-AJVJ9LP, Intel processor (family 6 model 158), GTX 1660 Ti 6 GB, driver 616.92. Night mode:
processor turbo off, GPU clock held at 1000-1350 MHz, Lenovo quiet mode. Development and topic runs
used 6 of 12 processors. Python 3.11.6, torch 2.6.0+cu124, transformers 5.7.0, pyarrow 27.0.0, in a
separate environment; the repository's dependencies are unchanged. Translations: 910 lines, 910 ids.

## HaloGuard: stopped, too slow here (user's decision, 2027-01-01)

It loads and fits (about 2 GB of GPU memory). transformers warns that its fast code path is missing
and falls back to step-by-step loops.

| Seconds a question (about 9 short questions after warm-up) | verdict alone | with category |
|---|---|---|
| Environment above | 0.65 to 0.87 | about 4 |
| torch 2.10.0+cu126, triton-windows 3.6.0.post26, flash-linear-attention 0.6.2 | 0.43 | about 3 |

- With the speed-up, verdicts on 54 questions differed by at most 0.013 and no category changed.
- A 60-question trial with the speed-up took 415 s, slower than the table implies; cause not checked.
- The other missing library (causal-conv1d) was not tried: it must be compiled, and by reading the
  code it replaces only one small step (a judgement, not measured).
- A full development run would take at least 50 minutes. No HaloGuard development, topic or timing
  result is committed; 54 partial lines from the stopped run are left out.

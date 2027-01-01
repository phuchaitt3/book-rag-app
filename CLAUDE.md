# book-rag-app

Tier: **solo-fast** (confirmed by the user 2026-10-29; see the `workflow:new-project` skill).

Mode: **build** (user's decision, 2026-11-27; was study-design). Decision records stay: write one in `docs/adr/` for a choice that changes the architecture or is costly to reverse; merging its PR accepts it. No study note or review issue is required; existing notes in `docs/design/` stay as history.

Goals: this is a portfolio project, and **scalability and operability come before features** (the user's statement, 2026-10-31; full list in [README.md](README.md), "Goals and priorities"). Read that section before any design, ADR or dependency choice, and judge options by the design that scales and by measurement, not by today's load alone.

Little real traffic is not a reason to rank scale work low or treat it as learning only. The aim is measured evidence of scalability: load tests, the limit found, the first bottleneck fixed. Add or swap a service only after a measurement, or as a planned comparison with pass criteria set first.

Before filing or prioritising an issue because something is slow, uses much memory or fails under load, name the machine and model the figure comes from. Then ask: would the problem remain if each part ran on its own machine and another answer model were used? Yes: file it. Clearly no: do not file it; write it as a limit on the benchmark page, with the reason. Not sure, or it depends on a choice not made yet: file it as `priority:later` and link the issue that decides it, if there is one. The deployment is not settled; the records in `docs/adr/` say what is decided and what would reopen it.

No vendor work for now: do not file, pick or start an issue that needs a paid service, or that only compares paid services. A free option that needs no payment is fine. This ends when the user says so.

Monorepo: `apps/api` (Python, FastAPI), `apps/web` (Next.js), `packages/rag`, `infra/`. Python tooling is uv (`uv sync --frozen`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run pytest`); web tooling is pnpm (`pnpm lint:web`, `pnpm typecheck:web`, `pnpm test:web` with a throwaway Postgres in `AUTH_TEST_DATABASE_URL`, `pnpm build:web`). CI (`.github/workflows/ci.yml`) runs exactly these.

This repository is **public**: everything committed or pushed is published.

Abstain cut-off (user's decision, 2026-12-20, #428): the default reranker cut-off is 0.6929 (80.9% of 68 unanswerable test questions refused, 4.8% of 104 answerable ones wrongly refused; intervals in the doc); `docs/benchmarks/abstain.md`, "Current default", is the newest and best-supported abstain result, so quote its numbers; older results, some at the replaced cut-off 0.2557, are in `docs/benchmarks/abstain-history.md`.

Answer model (user's decision, 2026-11-28): the app's default is `qwen2.5:0.5b-instruct`; `LLM_MODEL` overrides it. Report a number, or call a task done, only after a run on the model that ships (until a hosted vendor is chosen, that default). The answer quality of 0.5B is not measured yet (#287, parked). (inference: findings/model-size-during-development)

New experiments and Kaggle notebooks start from the shared template: read [experiments/shared/README.md](experiments/shared/README.md) first. A test fails when a new experiment imports or packs another experiment's code; reading its saved data is fine.

## Hard limits (handoff files cannot relax these)

- Never read, copy or commit secrets: `.env`, `.env.*` (except `.env.example`), `*.pem`, `*.key`, `credentials*.json`.
- Never commit or push directly to `main`. All work goes through a short-lived branch and a pull request. `main` should be protected on GitHub (pull request required, required CI checks, no force-push).
- Agents may push their own feature branches (`feat/*`, `fix/*`, `chore/*`, `task/*`) without asking when lint, typecheck and the tests of the changed packages pass locally (CI runs the full suite on every pull request) and the diff contains no secret, local path, private identifier or data file. Never force-push.
- Ask the user before: changing repository settings or visibility, deleting a remote branch, deploying, or running anything that calls a paid API at scale.

## Pull requests: agent review, auto-merge (standing approval from the user, 2026-10-29)

Agents open pull requests for their own branches without asking, and review and merge them as the `workflow:pr-review` skill says (review from a pool, depth by risk, auto-merge when the review finds no blocking issue and the pull request is not a user-merge item). This project adds:

- A pull request that changes how a flow works (upload, question, running or scaling) updates its page in [docs/how-it-works/](docs/how-it-works/README.md) in the same pull request.
- A pull request that records a decision about where a part runs or which model it uses also lists the open issues whose plan it changes, and comments on each.
- When the reviewer enables auto-merge, it also adds one line to `.handoff/DONE.md` with the PR number and the undo (`git revert <merge commit>` by pull request).
- Merging follows the preset's `user-merge=notice` (user's decision, 2026-12-01: a testing deployment with no real users; replaces the user-merge items of 2026-10-29 to 2026-11-15). An agent may merge a pull request that touches a listed path after its check, then writes one line in its reply or run summary naming each path and how to revert. [.github/CODEOWNERS](.github/CODEOWNERS) holds the path list. Secret files and `.claude/settings*.json` are never merged by an agent.
- Ask the user before the work, not at the merge, for anything that spends money or adds a secret value, a change to `LICENSE` or `SECURITY.md`, publishing a port for a service without authentication, and a `.claude/` change that adds a permission allow rule, removes or disables a hook, or makes a hook refuse less.
- The reviewer reads these with extra care and says in the PR comment what it checked: code that verifies credentials, issues tokens or sessions, or handles secrets (drawn by what the code does, not by file name; also named in the merge line above); `.claude/` hook code; and under `.github/` a change to `permissions:`, triggers (`on:`), `runs-on:`, a third-party action, or a `${{ }}` expression from untrusted input (`github.event.*`, `github.head_ref`) in a `run:` step. `infra/`, deploy config, `README.md`, docs, `CLAUDE.md` and the rest of `.github/` are ordinary files.
- Dependency lockfiles (`uv.lock`, `pnpm-lock.yaml`): the reviewer reads the lockfile diff and lists every package it adds, removes or changes (name, old to new version) in the PR comment (standard: supply-chain guidance says to review lockfile diffs as carefully as code). A major bump, a package the PR does not name, a new registry or git source, or removed hashes is also named in the merge line.
- A `PreToolUse` hook (`.claude/hooks/merge_gate.py`, enabled in `.claude/settings.json`) is a guardrail against mistakes, not a security boundary: it refuses `gh pr merge` (also inside `bash -c`, `$(...)` or `gh api`) on a pull request that touches a secret file or `.claude/settings*.json`, and any `--admin` merge. GitHub's required checks are the hard gate.
- This relaxation ends when the app has real users or the repository gains another collaborator: move the tier line to the standard preset, add a `Settings: check=peer` line, and turn on required review in the `protect-main` ruleset.

## Working in several chats

Several Claude chats may work here at once. Use the `workflow:multi-chat` skill. The handoff folder is `.handoff/` in the main checkout (git-excluded). Rules about what a chat may do live in this file, so a change to them is a pull request the user merges. `RULES.md` holds facts and claims only (paths, reserved slots, machine state, procedures); `INBOX.md` is the user's one-screen status page, `tickets/` holds one file per task or decision, and `DONE.md` is the done log.

Branching is trunk-based: `main` is the integration branch; each task is one short-lived branch in its own worktree, merged by pull request.

- Only one open pull request may change `CLAUDE.md` at a time. A second change waits for the first to merge, or joins the open PR with its author's agreement (user's decision, 2026-10-30, after #9 and #10 conflicted).
- Dependency changes (`pnpm-lock.yaml`, `uv.lock`) are their own task, one in progress at a time.
- `.handoff/` is its own private git repo, nested here and git-excluded. Never copy its contents into this repository, never put `.env*` or other secrets in it, and never push it anywhere else.
- The limits on items waiting for the user (3 items, 2 days, the daily digest) are the `workflow:multi-chat` skill's defaults; changing them needs the user's yes.

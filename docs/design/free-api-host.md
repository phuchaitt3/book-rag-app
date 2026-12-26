# Brief: a free API host with no card

**Needed for:** [#305](https://github.com/phuchaitt3/book-rag-app/issues/305), which re-plans [#23](https://github.com/phuchaitt3/book-rag-app/issues/23)   **Status:** decided 2026-12-26, see below. Nothing is deployed. Vendor facts checked 2026-11-24 on the pages linked; free tiers change often, so recheck before the deploy. **Open until:** [#23](https://github.com/phuchaitt3/book-rag-app/issues/23)

**Changed on 2026-12-25:** [ADR 0018](../adr/0018-one-fixed-copy-on-one-server.md) puts all parts together on one server. The recommendation below covers the API alone and is what remains if #23 finds no server within its budget.

**Decided on 2026-12-26 (owner):** the whole app goes on an Oracle Cloud Always Free server, and Groq's free plan writes the answers. See the next section; the rest of this page is the older comparison for the API alone.

## The whole app on a free server (checked 2026-12-26)

[ADR 0018](../adr/0018-one-fixed-copy-on-one-server.md) needs one server that holds every part. The owner now accepts a card when it only proves identity and nothing is charged; paid services stay out.

| Host | Card | Size | Why or why not |
|---|---|---|---|
| **[Oracle Cloud Always Free](https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm)** (chosen) | Credit or debit card [to prove identity](https://www.oracle.com/cloud/free/faq/); no prepaid or virtual card | 2 ARM processors, 12 GB, 200 GB disk | The only lasting free server found that is large enough |
| [Azure for Students](https://azure.microsoft.com/en-us/pricing/offers/ms-azr-0170p) | None; needs a full-time student's school email | $100 for 12 months | A 2-processor, 4 GB server costs about $31 to $41 a month in Southeast Asia ([price list](https://prices.azure.com/api/retail/prices)), so 2 to 3 months |
| Google Cloud free server | Not checked | [One e2-micro](https://cloud.google.com/free/docs/free-cloud-features), 1 GB | Too small |
| Hetzner, 8 GB | Paid | About EUR 8.49 a month before tax (search summary) | Paid; reported sold out in autumn 2026 |
| The owner's laptop behind a free [Cloudflare quick tunnel](https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/) | None | | No Server-Sent Events, the address changes at each restart, and the laptop must stay on |

**Limits of the Oracle server.** It can be out of stock in a region for a time. Oracle may take back a server that for 7 days stays under 20% on processor (95th percentile), network and memory, all three; the app's memory use alone stays below 20% (1.9 GB measured, 2.4 GB needed). Oracle cut the free size to the present one in June 2026 (search summary), so it can change again.

**ARM.** Qdrant, Redis, SeaweedFS and `pg_textsearch` 1.6.1 are published for ARM. Our own images build and run on it, but preparing a book is slow: about 16 s a passage on two processors ([measured](../operations/hosting.md#measured)).

**Why the answer model is not on the server.** With both models on a laptop's processor the first word took 16.9 s (median of 10 answers), and two questions at once failed at the app's 30 s limit ([load test](../benchmarks/load-test.md)). A server with two processors is probably slower (inference). [Groq's free plan](https://console.groq.com/docs/rate-limits) allows 8,000 tokens a minute and 200,000 a day for `openai/gpt-oss-20b`; at about 3,000 tokens a question that is 2 questions a minute and about 65 a day (calculated; a real question took about 3,100 tokens, [measured](../operations/hosting.md#the-answer-model)). Groq [does not keep request text by default](https://console.groq.com/docs/your-data). That it needs no card comes from search summaries only. This replaces the paid vendor of [ADR 0013](../adr/0013-hosted-answer-model-first.md) for the demo only: the text still leaves our server, so the demo holds only books that are free to share. Answer quality with this model is not measured.

**Still open for the deploy (#23):** how books get onto the server, the web address, backups, and what a reader sees when the daily limit is used up ([#517](https://github.com/phuchaitt3/book-rag-app/issues/517)).

## Problem

#23 planned Cloud Run for the API, which needs a billing account with a card. The project rule is free tiers with no card. Which free host runs the API container, and what does the web app show while that host is asleep?

## Requirements

- No card at signup, and no way to be billed by surprise (a hard stop at the limit is fine).
- Runs `apps/api/Dockerfile` as it is: Python 3.12 slim, uvicorn, reads `PORT` (default 8080), no local model in the image (embeddings and chat go to a model server by URL, `config.py`). Memory use of the API process is not measured; this brief assumes a few hundred MB and the deploy task must measure it.
- Keeps Vercel (web) and Neon (Postgres) unchanged: both are outside this question.
- Cold start is acceptable if the web app shows a "waking up the server" state and retries `/readyz`.
- Not covered here: the ingestion worker (`procrastinate`, a separate process in `compose.yaml`), the embedding and chat model server (Ollama today), S3 storage. None of the free web-service tiers below runs a worker, and a hosted model and storage need their own no-card answer. These are follow-up questions for the deploy task, not decided here.

## Options

| Host | No card? | Free limits | RAM / CPU | Idle behaviour |
|---|---|---|---|---|
| [Render](https://render.com/docs/faq) free web service | Yes ([Render](https://render.com/articles/platforms-with-a-real-free-tier-for-developers-in-2026)) | 750 free instance hours a month per workspace; over the included bandwidth with no card the services are suspended for the month (FAQ) | 512 MB, 0.1 CPU (third-party figure; confirm on the instance-types page) | Spins down after 15 min without traffic; about a minute to wake (FAQ) |
| [Hugging Face Spaces](https://huggingface.co/docs/hub/en/spaces-overview), Docker | No for Docker: the docs say Docker Spaces need a paid plan; community reports show HTTP 402 on cpu-basic | cpu-basic is free hardware, but Docker creation is gated | 2 vCPU, 16 GB | Sleeps after 48 h idle, fixed on free hardware |
| [Koyeb](https://www.koyeb.com/docs/faqs/pricing) Free Instance | No: the pricing FAQ says a card is needed (a $29 pre-authorisation hold, cancelled at once); the web service itself is never charged | One Free Instance per organisation, one region (Frankfurt or Washington), no Worker service ([instances](https://www.koyeb.com/docs/reference/instances)) | 512 MB, 0.1 vCPU, 2 GB disk | Scales to zero after 1 h idle |
| [Fly.io](https://fly.io/docs/about/free-trial/) | Trial only: $1 credit for 7 days with no card; the [free plan](https://docs.fly.io/about/free-plan) ($5 a month) needs a card | Trial: up to 10 Machines | Machine sizes are paid | The pricing page says card required, the trial page says no; sources disagree |
| [Railway](https://docs.railway.com/pricing/free-plan) | Yes (docs: Free plan, no card) | $1 of usage credit each month, no rollover; 30-day trial with $5 one-off ([trial](https://docs.railway.com/reference/pricing/free-trial)) | Trial: 1 GB, shared vCPU (the pricing page says 2 vCPU; sources differ) | Running deployments stop when credit ends; $1 a month is small for an always-on service, hours not computed here |

**Render free web service.** Fits the image with no change: Docker deploys are supported, it sets `PORT` for the service, and the API holds no model. Stateless API, so spin-down loses nothing. Risks: 512 MB is tight if memory use is above the assumption (to measure); 0.1 CPU makes the one-minute wake slower, because importing the app and opening the database pool happens inside it; the monthly hours cover one always-awake service, so spin-down is what keeps it inside the allowance; no worker process on the free tier. Free Render Postgres is not wanted (1 GB, expires after 30 days), Neon stays.

**Hugging Face Spaces.** The best hardware by far, but Docker Spaces are gated behind a paid plan, so it fails the no-card rule. A Gradio-only Space cannot run this FastAPI image.

**Koyeb.** Same size as Render, but a card is required for verification, so it fails the rule. It would otherwise be close: scale to zero after an hour is gentler than 15 minutes.

**Fly.io.** The trial is no-card but lasts 7 days and $1; the lasting free plan needs a card. Fails the rule for anything that must stay up.

**Railway.** No card, Docker works, but $1 a month of credit does not cover an always-on service, and it stops rather than sleeps when the credit runs out. Possible only as a demo that is allowed to go dark.

## Recommendation

**Render free web service**, with Vercel for web and Neon for Postgres kept. It is the only option that passes all three of: no card, runs our Docker image unchanged, and sleeps and wakes rather than stopping for the month. Accept the 15-minute spin-down and the roughly one-minute cold start.

The "waking up the server" state it implies: the web app calls `/readyz` on load; while the call is pending or fails it shows "waking up the server, about a minute" and retries with a short back-off, then shows the page. Neon scales to zero too, so the first `/readyz` after a long sleep may include the database wake as well; the state covers both. A scheduled ping to keep Render awake is not proposed: it would burn the 750 hours and treats a limit as a bug.

Before any deploy: measure the API's resident memory under a chat request (fits 512 MB or not), and time a cold start on 0.1 CPU. If memory does not fit, the next step is Koyeb with a card on file, which is the owner's call, or a smaller image.

## At 1000x the load

The free tier stops being the answer long before: one 0.1 CPU instance, no autoscaling, no worker. The container is plain and stateless, so the move is to any container platform (Cloud Run, Fly.io paid, Render paid) by changing deploy config, not code; that keeps the "portable" goal in the README. Next steps in order: a paid instance for the API, a separate worker service, a hosted model server and object storage.

## Read more

- [Render FAQ](https://render.com/docs/faq) (free spin-down, bandwidth suspension)
- [Hugging Face Spaces overview](https://huggingface.co/docs/hub/en/spaces-overview) (hardware, sleep time)
- [Koyeb pricing FAQ](https://www.koyeb.com/docs/faqs/pricing) and [instances](https://www.koyeb.com/docs/reference/instances)
- [Fly.io free trial](https://fly.io/docs/about/free-trial/) and [Railway free plan](https://docs.railway.com/pricing/free-plan)

# Hosting the whole app on one server

For [#23](https://github.com/phuchaitt3/book-rag-app/issues/23). **Nothing is hosted yet.** The setup below was started and checked on a laptop and on an ARM test machine; it has not run on the chosen server ([Oracle Cloud Always Free](../design/free-api-host.md#the-whole-app-on-a-free-server-checked-2026-12-26): 2 ARM processors, 12 GB). Why one server with one copy of each part: [ADR 0018](../adr/0018-one-fixed-copy-on-one-server.md).

## What a visitor can reach

```
browser ── 443 ──> proxy (Caddy) ──> web app
                        │
                        └─ /backend/... ──> API ──> Postgres, Qdrant, Redis, file store, Ollama
                                             └────> Groq (writes the answers), Cloudflare (embeds books and questions)
```

- **One entrance.** Only the proxy has open ports: 443, and 80, which sends visitors to 443. It gets the HTTPS certificate by itself.
- **The stores are out of reach.** Redis, Qdrant and the file store have no login. No port of theirs is open, and the proxy is on another network, so taking over the proxy alone does not reach them. Whoever takes over the web app or the API does reach them.
- **One address for the web app and the API**, so the web image does not contain the domain and no other site may call the API from a browser.
- **Only the API routes the web app uses** pass the proxy. `/metrics`, `/readyz` and the API's documentation pages answer 404 from outside.
- **A forgotten setting closes, never opens.** Without a password, key or domain nothing starts. Without `PUBLIC_BIND` the site answers on the server itself only. Sign-up is closed unless opened.

`compose.hosted.yaml` is a layer over `compose.yaml`, so versions and health checks have one source. The risk of a layer is that a port or password added below comes along; `scripts/test_hosted_compose.py` checks the combined result in CI.

## Start it

On the server, in a clone of the repository, once Docker is installed and the domain points to the server:

1. Write the settings. This makes the passwords on the server, so nobody else sees them:

   ```sh
   umask 077
   cat > .env <<END
   COMPOSE_FILE=compose.yaml:compose.ollama.yaml:compose.hosted.yaml
   PUBLIC_BIND=0.0.0.0
   SITE_DOMAIN=books.example
   POSTGRES_PASSWORD=$(openssl rand -hex 32)
   BETTER_AUTH_SECRET=$(openssl rand -hex 32)
   LLM_API_KEY=
   CLOUDFLARE_ACCOUNT_ID=
   CLOUDFLARE_API_TOKEN=
   ALERT_PING_URL=
   AUTH_SIGN_UP=open
   END
   ```

2. Open the file, put in the real domain, the Groq key, the account ID and key from Cloudflare (dashboard, "Workers AI", "Use REST API"), and the address for messages (["Messages when something is wrong"](#messages-when-something-is-wrong); `none` sends nothing).
3. `docker compose up -d --build`. The first start downloads the embedding model (about 1.2 GB), which stands in when Cloudflare fails ([ADR 0021](../adr/0021-hosted-embeddings-with-local-stand-in.md)).
4. Make your account on the site, change `AUTH_SIGN_UP` to `closed`, and run `docker compose up -d` again.

Letters and digits only in `POSTGRES_PASSWORD`, because it becomes part of an address. The database reads it only when it is first created: to change it later, change it in Postgres too (`ALTER ROLE`).

Oracle blocks ports 80 and 443 in two places: the network's security list, and the server's own firewall (from general knowledge of its Ubuntu images, not tested here).

## Check it

`infra/hosted/check.py` tests a copy from the outside and records its memory. It makes an account and uploads a book, so run it on a test copy, never on the real site:

```sh
export SITE_DOMAIN=bookrag.localhost AUTH_SIGN_UP=open LLM_PROVIDER=fake LLM_API_KEY=none CHAT_RATE_LIMIT=60
export EMBEDDING_PROVIDER=ollama EMBED_BATCH_SIZE=1 CLOUDFLARE_ACCOUNT_ID=none CLOUDFLARE_API_TOKEN=none ALERT_PING_URL=none
export POSTGRES_PASSWORD=$(openssl rand -hex 32) BETTER_AUTH_SECRET=$(openssl rand -hex 32)
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.hosted.yaml up -d --build
uv run python infra/hosted/check.py --domain bookrag.localhost
```

The [Hosted check workflow](../../.github/workflows/hosted-check.yml) does the same on a free ARM machine whenever the setup changes, with the local embedding model. Started by hand it can use Cloudflare instead, which needs the two values as secrets of the repository. Checked by hand as well (laptop, 2026-12-26): with sign-up closed a new account is refused and an existing one signs in; five wrong passwords, each with a made-up visitor address, are stopped after the third; the proxy cannot connect to Postgres, Redis, Qdrant or the file store.

## Is the local model standing in?

A wrong or expired key, a used-up day or an outage at Cloudflare stops nothing: the local model takes over, and new books take far longer. One number tells, the requests to Cloudflare that failed since the last one that worked, over the API and the worker together. On the server:

```sh
docker compose exec api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8080/metrics').read().decode())" | grep '^hosted_embedder'
```

0 means that Cloudflare works. Above 0 the local model stands in; what to do: [runbook](runbook.md#hostedembedderdown). No line means that Redis could not be read, or that `EMBEDDING_PROVIDER` is not `cloudflare`. Only a question or a book makes the app ask Cloudflare, so on a quiet site the number is as old as the last one.

The dashboard shows it over time, next to the alert `HostedEmbedderDown`, which also sends a message (below). The dashboard is not started by default. On the server, `docker compose -f compose.yaml -f compose.ollama.yaml -f compose.hosted.yaml -f compose.observability.yaml up -d prometheus grafana`, then on your own computer `ssh -L 3001:127.0.0.1:3001 <server>`, and open http://localhost:3001. Its ports are open on the server itself only.

## Messages when something is wrong

```
API ──> Prometheus (evaluates alerts.yml) ──> alerts.sh, every 5 minutes ──> "fine" / "failed: <which alert>" ──> Healthchecks.io ──> e-mail
```

- **An alert fires:** the server reports a failure with the names of the alerts, and Healthchecks.io writes an e-mail. What to do: [runbook](runbook.md).
- **The server is off, or this part stopped:** no report arrives, and Healthchecks.io writes an e-mail after 20 minutes. A server that is off cannot send a warning itself, which is why the messages do not come from the server.
- **It is over:** a second e-mail says so. While one alert fires, another one starting sends no new e-mail; the text of the latest report on the Healthchecks.io page names both.

**Set it up:** in the Healthchecks.io account ([how to get one](offsite-backup.md#3-make-the-message-service-browser)) add a second check, name `book-rag alerts`, schedule "Simple", period 5 minutes, grace time 15 minutes. Put its address into `.env` as `ALERT_PING_URL` and run `docker compose up -d`. Whoever has the address can report that all is well, so treat it like a password. Test it once: `docker compose stop api`, wait for the e-mail (up to 8 minutes), `docker compose start api`.

**Which rules make sense on a site with few visitors** (read through 2026-12-27; [examples](alerts.test.yml) run in CI):

- `RetrievalSlow` and `ChatFirstTokenSlow` fired after a single slow question, because one of one is 100%. They now need 5 questions in 30 minutes, as the other chat rules already did. The price: with fewer questions than that, slow ones, and questions that get no reply at all (a 5xx), send no message.
- `ReadinessFailing` (the database does not answer) could never fire, because nothing asked the API whether it is ready. Its container now asks twice a minute.
- `AnswerModelFailing` needs one question that the answer model's service refuses (wrong key, used-up limit), or two in a row without a whole answer, and 5 minutes. It ends with the next whole answer or a restart of the API, so ask a question after a repair. Checked once on the laptop (2026-12-27) with a stand-in service that refused the key and a real Prometheus, with the 5 minutes cut to 10 seconds: one question raised it, the next whole answer ended it.
- `HostedEmbedderDown` stays on until a request to Cloudflare works again, and only a question or a book makes one. After a repair, ask a question.
- `IngestionStuck` also fires when books wait over 15 minutes because the local model is preparing one. True, and slow rather than broken.
- `RerankerFallbackRateHigh` stays silent: the reranker is off here.

**Prometheus** has no login, so it has no open port. It keeps 30 days, at most 1 GB, in its own volume, which is not backed up. The rules look back 6 hours at most; the rest is for the dashboard.

**Checked** on the ARM test machine by the [Hosted check workflow](../../.github/workflows/hosted-check.yml), with a small server in the place of Healthchecks.io (one run, 2026-12-27, rules asked every 15 s): a healthy copy reported "fine", and backup, restore and restarts raised no alarm. With the API stopped the failure arrived after 2 min 21 s and named `ApiTargetDown`; with the API back, "fine" followed. Prometheus took at most 23 MB and the reporting 1 MB, in the first minutes of a new copy. Not measured: its memory and disk use after days.

**Why this way:** Prometheus' own Alertmanager would be one more service, and it reports "over" to the same address as "failed", which Healthchecks.io would take for another failure. A line in `crontab` would work too, but is one more step to forget; a container starts with the app.

## Back up and restore

```sh
infra/hosted/backup.sh                       # into ~/book-rag-backups
infra/hosted/restore.sh <folder of a backup> # into an empty copy only
```

On the server these two are parts of something larger: every night `nightly.sh` makes a backup, locks it and puts it outside the server, and `fetch.sh` gets one back. Keys, storage, messages and all steps: [Backups outside the server](offsite-backup.md).

**What is in a backup:** the whole database (accounts, books, passages, their vectors) and the uploaded PDFs. The app stays in use while it is made. The newest 7 stay (`BACKUP_KEEP`). It holds password hashes, e-mail addresses and every uploaded book, so keep it as private as the server. `backup.sh` alone leaves it readable; on the server use `nightly.sh`.

**What is not:**

- Qdrant: the restore fills it again from Postgres.
- `.env`. A new server gets new passwords, and the restore works with them.
- The keys that sign the login tokens. They are locked with the old `BETTER_AUTH_SECRET`, so the restore removes them and the web app makes new ones. Everybody signs in again, with the password they had.
- Redis: the worker finds waiting books in Postgres.

**Bring one back:** do steps 1 and 2 of "Start it" on the new server, copy the backup folder there, and run `restore.sh` in place of step 3. It checks the files first, and stops without a change when the copy already has an account or a book. To go back to an older state on the same server, first put the data aside or remove it by hand; the script never does that.

**The same way brings prepared books to a new server:** run this stack on a faster machine, make the account and upload the books there, back up, and restore on the server. It works for the first fill only. Adding a book to a server in use needs its own import, which does not exist.

**Checked** on the laptop (2026-12-26, one 2-page book of 5 passages, fake answers): the copy was backed up, its data removed, and the backup restored into an empty copy with other passwords and sign-up closed. The account signed in, both questions found the same passages in the same order, the PDF was the same, and a second restore was refused. The backup took 8 s and the restore 54 s. The [Hosted check workflow](../../.github/workflows/hosted-check.yml) repeats this on an ARM machine, where the restore took 23 s. Not checked: a large backup, a backup from an older version of the app, and one made on the laptop and restored on ARM.

## Measured

### With Cloudflare's embeddings (the default here)

One run each on the ARM test machine (Neoverse-N2, 2 of 4 processors switched on), 2026-12-27, with 10 questions one after the other and fake answers. The log shows that the local model never stood in. Raw files: [8 pages](../../experiments/hosted/results/2026-12-27-arm-cloudflare.json), [300 pages](../../experiments/hosted/results/2026-12-27-arm-cloudflare-300-pages.json).

| | 8 pages, Cloudflare | 8 pages, local model | 300 pages, Cloudflare |
|---|---|---|---|
| Passages | 18 | 18 | 691 |
| Until the book was ready | **2.6 s** | 291 s | **20.7 s** |
| Until the passages for a question arrived, median (slowest) | 0.22 s (0.55 s) | 0.6 s (1.4 s) | 0.25 s (0.73 s) |
| Highest memory of all parts together | 0.6 GB | 1.9 GB | 0.7 GB |

- **Preparing a book is no longer the limit.** The books are generated text; scanned pages still need the server's own processors and are not measured.
- **The stand-in is not in these figures.** Its model is not loaded until it is needed: then memory rises to about the local model's 1.9 GB, and the first question also waits for the model to load: 4.2 s until its passages arrived, 0.5 s for the next one (one run on the ARM test machine, 2026-12-27, with a wrong key on purpose and the model file read from the disk again). That is within the 20 s a question has for its search. A service that hangs instead of refusing adds up to 8 s.

### With the local embedding model

These are also the figures for the time the local model stands in. One run on each machine, 2026-12-26: an 8-page generated PDF (18 passages), then 10 questions, one after the other. The answers were fake. Raw files: [results](../../experiments/hosted/results/).

| | ARM test machine | Laptop |
|---|---|---|
| Processor | Neoverse-N2, 2 of 4 processors switched on, 16 GB | Intel i7-9750H, 12 threads, no graphics card used, Docker held to 4 GB, night mode |
| Highest memory of all parts together | **1.9 GB** | 2.5 GB |
| Until the book was ready | **291 s, about 16 s for each passage** | 37 s, about 2 s |
| Until the passages for a question arrived, median (slowest) | 0.6 s (1.4 s) | 0.17 s (0.68 s) |

Highest memory of each part, ARM / laptop, in MB: Ollama with the embedding model 1,298 / 1,755; worker 270 / 190; API 154 / 164; file store 65 / 97; web app 61 / 87; Postgres 49 / 76; Qdrant 22 / 96; proxy 18 / 34; Redis 7 / 10.

What this means for a server with 2 processors and 12 GB:

- **Memory is not the limit.** Even with several books in Postgres and Qdrant there is a lot of room. Not covered: scanned pages, large books, and what the system itself uses.
- **Preparing a book is.** At 16 s a passage, 600 passages take about 2.7 hours (calculated; roughly a 300-page book, at the 2 passages a page of our synthetic books). Meanwhile a question waits for the passage being embedded, up to 16 s of the 20 s it is allowed (calculated, not measured). The chosen server's processor is an older kind and may be slower still (inference).
- **Oracle may see the server as idle.** It can take back a server that stays under 20% on processor, network and memory for 7 days. 1.9 GB is 16% of 12 GB, and with Cloudflare the app uses about 0.6 GB, so its memory alone does not prevent that.

A first ARM run let the containers use only 2 of 4 active processors. Ollama's threads then probably slowed each other down: a question took 3.2 s (median) and the book 320 s. The run above has the other two switched off.

## The answer model

Checked against the real service on 2026-12-27 ([#168](https://github.com/phuchaitt3/book-rag-app/issues/168)): `openai/gpt-oss-20b` on Groq's free plan, with little thinking (`low`), from a PC at home. The app's own prompt and adapter were used, with 6 passages of the public-domain history book for each question. The passages were chosen by the script, evidence included, not by the app's search. Script: [groq_check.py](../../experiments/hosted/groq_check.py); raw files: [first run](../../experiments/hosted/results/2026-12-27-groq.json), [long answers](../../experiments/hosted/results/2026-12-27-groq-long.json).

**The answer length limit is 2,048 tokens here, not the app's 512.** The rule set before the first run was that 512 is enough if none of 24 answers is cut off or empty. Three were cut off, so it is not. In a second run with a limit of 2,048, 11 long requests (the three above and 8 of the form "retell this part of the chapter in detail") gave 10 whole answers of 486 to 1,235 tokens. The eleventh repeated one table row until the limit, which no limit would mend. The rule for choosing was the smallest of 1,024, 1,536 and 2,048 that is at least 1.25 times the longest answer; counting the 10 whole answers, that is 2,048. The higher limit did not take more of the minute's tokens in advance.

| 24 questions, one at a time, limit 512 | Median | Highest |
|---|---|---|
| Until the first word | 0.95 s | 1.45 s |
| Until the end | 1.0 s | 1.5 s |
| Tokens sent | 3,003 | 3,181 |
| Tokens written, thinking included | 116 | 512 (cut off) |

**Limits seen.** 8,000 tokens a minute, and 100 requests a day by the service's reply (`x-ratelimit-limit-requests`, with one coming back every 14.4 minutes). A refused try counted as a request too. The 200,000 tokens a day are used up first, after about 65 questions.

**Four questions at once** were all answered: three within 1 s, the fourth after two refusals and 19.7 s. So `ANSWER_LIMIT` stays 4: the tokens of the minute run out before the places do. One try, so a rough figure.

**Refusals.** Too many tokens in a minute: 429 with a wait of 6 and 12 s. Wrong key: 401. Unknown model: 404. The app sorted all three correctly into "try again" and "final".

**Answer quality is not measured, and these answers show reasons to measure it.** Of the 16 questions whose evidence was among the passages, 3 were answered with "the passages do not say". At least one answer contradicts itself (who had to retreat on the Bạch Đằng river), and one Vietnamese question got an English reply. The model still gets the sampling settings meant for Qwen ([#391](https://github.com/phuchaitt3/book-rag-app/issues/391)); whether that matters is not tested.

## Not done yet

- **What the reader sees when an answer is cut off at the length limit.** Nothing: it looks finished ([#600](https://github.com/phuchaitt3/book-rag-app/issues/600)). Seen on 1 of 11 long requests above, at the new limit too.
- **A message when Groq fails** ([#606](https://github.com/phuchaitt3/book-rag-app/issues/606)). The reader sees an error, but no rule counts it.
- **A message when the site cannot be reached although the server runs**, for example the web app or the proxy is down, or the certificate has run out. The rules see the API only.
- **[Messages](#messages-when-something-is-wrong) through the real Healthchecks.io.** Checked against a stand-in for it only.
- **[Backups outside the server](offsite-backup.md) against Oracle itself.** Built, and checked against a test storage only. It does not protect against losing the Oracle account, which takes the server and the backups.
- **What a reader sees when the daily limit is used up** ([#517](https://github.com/phuchaitt3/book-rag-app/issues/517)). What Groq then answers was not seen either. `CHAT_RATE_LIMIT` is 2 questions a minute for each user here, near what the free plan allows for everyone together.
- **Reporting the processor use of the API**, the signal for a second copy (ADR 0018).
- **Password reset** ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)): a forgotten password cannot be reset.

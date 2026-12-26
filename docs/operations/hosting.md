# Hosting the whole app on one server

For [#23](https://github.com/phuchaitt3/book-rag-app/issues/23). **Nothing is hosted yet.** The setup below was started and checked on a laptop and on an ARM test machine; it has not run on the chosen server ([Oracle Cloud Always Free](../design/free-api-host.md#the-whole-app-on-a-free-server-checked-2026-12-26): 2 ARM processors, 12 GB). Why one server with one copy of each part: [ADR 0018](../adr/0018-one-fixed-copy-on-one-server.md).

## What a visitor can reach

```
browser ── 443 ──> proxy (Caddy) ──> web app
                        │
                        └─ /backend/... ──> API ──> Postgres, Qdrant, Redis, file store, Ollama
                                             └────> Groq (writes the answers)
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
   AUTH_SIGN_UP=open
   END
   ```

2. Open the file, put in the real domain and the Groq key.
3. `docker compose up -d --build`. The first start downloads the embedding model (about 1.2 GB).
4. Make your account on the site, change `AUTH_SIGN_UP` to `closed`, and run `docker compose up -d` again.

Letters and digits only in `POSTGRES_PASSWORD`, because it becomes part of an address. The database reads it only when it is first created: to change it later, change it in Postgres too (`ALTER ROLE`).

Oracle blocks ports 80 and 443 in two places: the network's security list, and the server's own firewall (from general knowledge of its Ubuntu images, not tested here).

## Check it

`infra/hosted/check.py` tests a copy from the outside and records its memory. It makes an account and uploads a book, so run it on a test copy, never on the real site:

```sh
export SITE_DOMAIN=bookrag.localhost AUTH_SIGN_UP=open LLM_PROVIDER=fake LLM_API_KEY=none CHAT_RATE_LIMIT=60
export POSTGRES_PASSWORD=$(openssl rand -hex 32) BETTER_AUTH_SECRET=$(openssl rand -hex 32)
docker compose -f compose.yaml -f compose.ollama.yaml -f compose.hosted.yaml up -d --build
uv run python infra/hosted/check.py --domain bookrag.localhost
```

The [Hosted check workflow](../../.github/workflows/hosted-check.yml) does the same on a free ARM machine whenever the setup changes. Checked by hand as well (laptop, 2026-12-26): with sign-up closed a new account is refused and an existing one signs in; five wrong passwords, each with a made-up visitor address, are stopped after the third; the proxy cannot connect to Postgres, Redis, Qdrant or the file store.

## Measured

One run on each machine, 2026-12-26: an 8-page generated PDF (18 passages), then 10 questions, one after the other. The answers were fake. Raw files: [results](../../experiments/hosted/results/).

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
- **Oracle may see the server as idle.** It can take back a server that stays under 20% on processor, network and memory for 7 days. 1.9 GB is 16% of 12 GB, so the app's memory alone does not prevent that.

A first ARM run let the containers use only 2 of 4 active processors. Ollama's threads then probably slowed each other down: a question took 3.2 s (median) and the book 320 s. The run above has the other two switched off.

## Not done yet

- **How books get onto the server**, given the time above: prepare them on a faster machine and copy the data over, or use a hosted embedding model. Decide before the deploy.
- **A real answer from Groq.** The checks use a fake answer model. With the first key: does an answer fit in 512 tokens, which includes the model's thinking (`LLM_REASONING_EFFORT` is `low` here)?
- **Backups** of Postgres and the file store. Qdrant needs none: it is filled again from Postgres.
- **What a reader sees when the daily limit is used up** ([#517](https://github.com/phuchaitt3/book-rag-app/issues/517)) and retries ([#168](https://github.com/phuchaitt3/book-rag-app/issues/168)). `CHAT_RATE_LIMIT` is 2 questions a minute for each user here, near what the free plan allows for everyone together.
- **Reporting the processor use of the API**, the signal for a second copy (ADR 0018).
- **Password reset** ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)): a forgotten password cannot be reset.

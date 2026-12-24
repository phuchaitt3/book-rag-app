# 0006: Better Auth, with users in our own Postgres

**Status:** Accepted   **Date:** 2026-10-30
**Decided by:** agents   **Confidence:** medium
**Review:** [#39](https://github.com/phuchaitt3/book-rag-app/issues/39)   **Study note:** [docs/design/0006-better-auth.md](../design/0006-better-auth.md)

## Context

Uploading books and keeping a personal library need accounts: the app must know who a request comes from and show a user only their own books. The system is two programs, a Next.js web app and a FastAPI API, and both must agree on who the user is.

When this was decided the app had no user concept. Since then each book has an owner id and every query filters by it ([#230](https://github.com/phuchaitt3/book-rag-app/issues/230)), with a development header standing in for sign-in. [#410](https://github.com/phuchaitt3/book-rag-app/issues/410) builds the sign-in and replaces that header.

Requirements: email and password sign-in, with Google sign-in welcome, and two-factor and passkeys later; no fixed monthly fee, and no cost that grows per user on a hobby project; the API stays stateless, running as copies that can restart any time; a user never sees another user's books or chats; the web app is on Next.js 16.4, where `middleware.ts` became `proxy.ts`. Users: the owner and a few testers now (estimate).

## Options considered

- **A. A hosted identity service** (Clerk, Auth0, WorkOS). Least work; two-factor and passkeys come ready. Free only up to a threshold of monthly active users, then billed per user; users live in the vendor's database, so leaving means exporting them and often forcing password resets.
- **B. Auth.js in the Next.js app.** Free, users can live in our Postgres. No built-in two-factor for password sign-in, its passkey provider is documented as experimental (checked 2026-10-31), and its session is made for the Next.js app, so FastAPI needs a token format and verifier built on top.
- **C. Better Auth in the Next.js app, users in our Postgres, JWTs for the API.** An open-source TypeScript library with two-factor, passkeys and social sign-in as plugins and a JWT plugin that publishes public keys at a JWKS URL. No per-user fee, and we own the data. We run and secure the auth code, need our own email provider, and the library is younger.
- **D. Our own auth in FastAPI.** Full control. Password hashing, reset flows, rate limiting and token theft are easy to get subtly wrong, and nothing here needs custom behaviour.

The full comparison is in the study note.

## Decision

Use Better Auth in the Next.js app. It stores users in our own PostgreSQL and issues JWTs through its JWT plugin. FastAPI verifies each token's signature against the JWKS endpoint, checks its issuer, audience and expiry with a fixed algorithm, and reads the user ID from it; the token carries nothing else about the user. Better Auth's tables live in their own `auth` schema (changed 2026-12-22, see the change log).

## Why

Cost and lock-in rule out A for a project that should stay free to run; the user table is the hardest thing to move later, so it stays in a database we control. Two-factor and passkeys are needed eventually and are plugins in C but code we write in B. Because the API is a separate service, tokens fit better than a cookie only the web app can read. D is ruled out by risk, not effort: a maintained library is reviewed by many more people than our own code would be.

Tokens suit a stateless API: FastAPI checks a signature against a cached public key, with no session lookup, so API copies share no state. The browser keeps a normal cookie session with the web app, which obtains a short-lived token to call the API.

The decision rests on these assumptions: Better Auth stays maintained and keeps its JWT plugin; one Postgres is enough for users (ADR 0002); the API is called from the web app, not by third-party clients. If a hosted vendor's free tier proves large enough and the third assumption weakens, A becomes reasonable again.

## Consequences

- No per-user fees and no extra vendor; the API stays stateless; we own the user table and its migrations.
- Auth code is security-sensitive and involves secrets, so changes to it are merged by the owner (`CLAUDE.md`, "Pull requests").
- Two programs write to one database. Better Auth migrates its own tables (`user`, `session`, `account`, `verification`, `jwks`, later `rateLimit` and the two-factor and passkey tables); Alembic migrates the rest. Alembic compares only `public`, so it never sees the `auth` schema and needs no table list. `books.owner_id` holds the user ID as text, without a foreign key, because the two programs migrate separately and in any order; deleting an account therefore does not delete its books.
- Books from before accounts belong to `dev-user`, which nobody can sign in as. One command moves them to a real account (README, "Books from before accounts").
- Sign-in attempts are counted in Postgres, so copies of the web app share the limit. No visitor-address header is trusted unless `AUTH_CLIENT_IP_HEADER` names the one our own proxy sets, because a visitor could forge it to get a fresh limit. Without it all visitors share one limit, so one person guessing passwords can block sign-in for everyone; a hosted copy therefore refuses to start sign-in until it is set.
- A forgotten setting closes access, never opens it ([#446](https://github.com/phuchaitt3/book-rag-app/issues/446)). "Hosted" means that the host in `BETTER_AUTH_URL` is not `localhost`, `127.0.0.1` or `[::1]`. A hosted copy refuses the secret in `compose.yaml`, a secret under 32 characters and a missing `AUTH_CLIENT_IP_HEADER`, and takes no new accounts unless `AUTH_SIGN_UP=open`. The API ignores the development header unless `ENVIRONMENT` is set to `development` or `test`. Not covered: a server that runs `compose.yaml` unchanged looks local, so its public passwords and open header stay; that file is for local use only.
- Guesses at one account from many addresses are limited too: 10 failed tries, then a wait of 10 minutes after the last counted one. A browser that has signed in to the account before carries a signed cookie and has its own count, so a guesser cannot lock the owner out there. The owner on a new browser does wait while an attack lasts and up to 10 minutes after it.
- Tokens cannot be taken back: a JWT stays valid until it expires. Lifetime is short (the plugin defaults to 15 minutes, docs read 2026-10-31) and sign-out and ban rely on the session behind the web app; a deny-list is the next step if that is not enough.
- A new API dependency to verify tokens means a lockfile change, its own task.
- Data isolation is a separate decision: verifying the caller does not stop one user reading another's books. Checks in the application, enforced in one place, come first; Postgres row-level security needs its own ADR before the hosted demo.
- Next steps as load grows, in order: the web app connects through the pooler while migrations use the direct URL; a transactional email provider ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)); a cleanup job for expired sessions; token verification needs no change (the API already refetches the JWKS on an unknown key ID). Beyond that, a hosted vendor (A). The analysis is in the study note.

## Change log

- 2026-10-31: rewritten to the full template; the Auth.js, rate-limit and Alembic claims were checked against the docs and linked, and a wrong reason against option B (the `proxy.ts` rename) was removed ([#71](https://github.com/phuchaitt3/book-rag-app/issues/71), [#75](https://github.com/phuchaitt3/book-rag-app/issues/75), [#79](https://github.com/phuchaitt3/book-rag-app/issues/79)). Decision unchanged.
- 2026-10-31: auth tables stay in the `public` schema with an `include_object` filter, not their own schema ([#86](https://github.com/phuchaitt3/book-rag-app/issues/86)).
- 2026-11-01: rewritten to the short template; terms, options in depth, the Alembic reasoning and the 1000x analysis moved to the study note, the decision unchanged ([#128](https://github.com/phuchaitt3/book-rag-app/issues/128)).
- 2026-12-22: built, status Accepted ([#410](https://github.com/phuchaitt3/book-rag-app/issues/410)). Changed while building: (1) the auth tables get their own `auth` schema through Better Auth's `database.schemaName`, not `public` with an `include_object` list; the docs now say the setting covers runtime queries and migrations, which was the open doubt in [#86](https://github.com/phuchaitt3/book-rag-app/issues/86), and a test confirms it; (2) the token carries only the user ID, where the library's default is the whole user record; (3) the API also checks issuer, audience and expiry; (4) sign-in limits are counted in Postgres from the start, and no visitor-address header is trusted by default; (5) `dev-user` books need a one-time move. Password reset, email verification ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)) and Google sign-in ([#444](https://github.com/phuchaitt3/book-rag-app/issues/444)) are not built.
- 2026-12-23: sign-in made safe to host ([#446](https://github.com/phuchaitt3/book-rag-app/issues/446)); the decision is unchanged. Reasons: (1) the limit per account exists because Better Auth counts per visitor address only, and [OWASP](https://cheatsheetseries.owasp.org/cheatsheets/Authentication_Cheat_Sheet.html) says to count per account; 10 per 10 minutes is about 60 an hour, under the 100 an hour of [ASVS 4.0.3, 2.2.1](https://github.com/OWASP/ASVS/blob/v4.0.3/4.0/en/0x11-V2-Authentication.md). (2) Known browsers are counted apart, not everyone locked together, because a plain lock lets anyone shut the owner out ([OWASP, device cookies](https://owasp.org/www-community/Slow_Down_Online_Guessing_Attacks_with_Device_Cookies)). (3) The counts have their own table, because Better Auth deletes rows of its `rateLimit` table after 60 seconds. (4) One point of [NIST SP 800-63B-4, 3.2.2](https://pages.nist.gov/800-63-4/sp800-63b.html) is not followed: it disables a password after at most 100 failures in a row. Without a password reset that would lock an owner out for good; revisit with [#443](https://github.com/phuchaitt3/book-rag-app/issues/443).
- 2026-12-24: data isolation checked on every route, MCP tool and query; no gap found ([#495](https://github.com/phuchaitt3/book-rag-app/issues/495)). Checks in the application are the choice for now. A test fails when a route or tool is added without naming the test in which a second user is refused. Postgres row-level security, a second layer that would hold even if a query forgot its filter, is decided before a public demo; it waits because the only users now are the owner and testers.

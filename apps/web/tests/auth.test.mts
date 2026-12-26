// Sign-in against a real Postgres. Needs AUTH_TEST_DATABASE_URL: an empty, throwaway database.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { after, before, test } from "node:test";

import { getMigrations } from "better-auth/db/migration";
import { createLocalJWKSet, jwtVerify } from "jose";

import { MAX_FAILURES, WINDOW_MS } from "../src/lib/account-limit.ts";
import { readAuthSettings } from "../src/lib/auth-settings.ts";
import { API_AUDIENCE, createAuth } from "../src/lib/auth.ts";

const url = process.env.AUTH_TEST_DATABASE_URL;
if (!url) throw new Error("AUTH_TEST_DATABASE_URL is not set");

const BASE = "http://localhost:3000";
const { auth, pool } = createAuth(
  {
    BETTER_AUTH_URL: BASE,
    BETTER_AUTH_SECRET: "test-only-secret-test-only-secret-0123",
    AUTH_RATE_LIMIT: "on",
  },
  url,
);

const post = (path: string, body: object, headers: Record<string, string> = {}) =>
  auth.handler(
    new Request(`${BASE}/api/auth${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Origin: BASE, ...headers },
      body: JSON.stringify(body),
    }),
  );
const get = (path: string, cookie = "") =>
  auth.handler(new Request(`${BASE}/api/auth${path}`, { headers: { cookie } }));
const cookieOf = (res: Response) =>
  res.headers.getSetCookie().map((c) => c.split(";")[0]).join("; ");

// The same app as it is configured on a server, behind a proxy that sets the visitor's address.
const HOSTED_BASE = "https://books.example.com";
const VISITOR = "x-visitor-address";
const HOSTED_ENV = {
  BETTER_AUTH_URL: HOSTED_BASE,
  BETTER_AUTH_SECRET: "another-test-only-secret-another-0123",
  AUTH_CLIENT_IP_HEADER: VISITOR,
};
const hosted = createAuth(HOSTED_ENV, url);
const hostedOpen = createAuth({ ...HOSTED_ENV, AUTH_SIGN_UP: "open" }, url);
const PASSWORD = "correct horse battery";

let addresses = 0;
const newAddress = () => `198.51.${100 + Math.floor(++addresses / 250)}.${addresses % 250}`;

/** One request to the hosted app. Each comes from a new address unless one is given. */
const visit = (
  path: string,
  body: object,
  { from = newAddress(), cookie = "", app = hosted } = {},
) =>
  app.auth.handler(
    new Request(`${HOSTED_BASE}/api/auth${path}`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: HOSTED_BASE,
        [VISITOR]: from,
        cookie,
      },
      body: JSON.stringify(body),
    }),
  );
const guess = (email: string, options = {}) =>
  visit("/sign-in/email", { email, password: "wrong password here" }, options);
const signIn = (email: string, options = {}) =>
  visit("/sign-in/email", { email, password: PASSWORD }, options);

/** Creates an account and returns the known-browser cookie it was given, without the session. */
async function newAccount(email: string): Promise<string> {
  const body = { name: "x", email, password: PASSWORD };
  const res = await visit("/sign-up/email", body, { app: hostedOpen });
  assert.equal(res.status, 200);
  return knownBrowser(res);
}
function knownBrowser(res: Response): string {
  const cookie = res.headers.getSetCookie().find((c) => c.includes("known_device"));
  assert.ok(cookie, "no known-browser cookie");
  assert.match(cookie, /HttpOnly/i);
  assert.match(cookie, /Secure/);
  return cookie.split(";")[0];
}
async function failUntilLimit(email: string) {
  for (let i = 0; i < MAX_FAILURES; i++) assert.equal((await guess(email)).status, 401);
}

before(async () => {
  // A table of the same name in `public` must be left alone.
  await pool.query('create table public."user" (decoy int)');
  await (await getMigrations(auth.options)).runMigrations();
});
after(() => Promise.all([pool.end(), hosted.pool.end(), hostedOpen.pool.end()]));

test("the tables are in their own schema, and a second migration changes nothing", async () => {
  const { rows } = await pool.query(
    "select table_name from information_schema.tables where table_schema = 'auth' order by 1",
  );
  assert.deepEqual(
    rows.map((r) => r.table_name),
    ["account", "jwks", "rateLimit", "session", "signInFailure", "user", "verification"],
  );
  const again = await getMigrations(auth.options);
  assert.equal(again.toBeCreated.length + again.toBeAdded.length, 0);
  const decoy = await pool.query('select * from public."user"');
  assert.deepEqual(decoy.fields.map((f) => f.name), ["decoy"]);
});

test("two users get different ids, in a token that carries nothing else about them", async () => {
  const subjects = [];
  for (const name of ["an", "binh"]) {
    const signUp = await post("/sign-up/email", {
      name,
      email: `${name}@example.com`,
      password: "correct horse battery",
    });
    assert.equal(signUp.status, 200);
    const { token } = await (await get("/token", cookieOf(signUp))).json();
    const keys = createLocalJWKSet(await (await get("/jwks")).json());
    const { payload } = await jwtVerify(token, keys, { issuer: BASE, audience: API_AUDIENCE });
    assert.deepEqual(Object.keys(payload).sort(), ["aud", "exp", "iat", "iss", "sub"]);
    assert.equal(payload.exp! - payload.iat!, 15 * 60);
    subjects.push(payload.sub);
  }
  assert.equal(new Set(subjects).size, 2);
});

test("without a session there is no token", async () => {
  assert.equal((await get("/token")).status, 401);
});

test("password guesses are limited, and a forged address does not reset the limit", async () => {
  const statuses = [];
  for (let i = 0; i < 5; i++) {
    const res = await post(
      "/sign-in/email",
      { email: "an@example.com", password: "wrong password here" },
      { "X-Forwarded-For": `203.0.113.${i}` },
    );
    statuses.push(res.status);
  }
  assert.deepEqual(statuses, [401, 401, 401, 429, 429]);
  const { rows } = await pool.query('select count(*)::int as n from auth."rateLimit"');
  assert.ok(rows[0].n > 0, "the counters are not in the database");
});

test("a hosted copy refuses settings that would leave sign-in open to abuse", () => {
  const compose = readFileSync(new URL("../../../compose.yaml", import.meta.url), "utf8");
  const composeSecret = /BETTER_AUTH_SECRET:-([^}]+)\}/.exec(compose)?.[1];
  assert.ok(composeSecret, "compose.yaml has no fallback secret any more");

  const refused = (change: object, message: RegExp) =>
    assert.throws(() => readAuthSettings({ ...HOSTED_ENV, ...change }), message);
  refused({ BETTER_AUTH_SECRET: composeSecret }, /BETTER_AUTH_SECRET must be your own/);
  refused({ BETTER_AUTH_SECRET: "x".repeat(31) }, /BETTER_AUTH_SECRET must be your own/);
  refused({ BETTER_AUTH_SECRET: undefined }, /BETTER_AUTH_SECRET is not set/);
  refused({ AUTH_CLIENT_IP_HEADER: undefined }, /AUTH_CLIENT_IP_HEADER is not set/);
  refused({ AUTH_CLIENT_IP_HEADER: "" }, /AUTH_CLIENT_IP_HEADER is not set/);
  refused({ AUTH_SIGN_UP: "yes" }, /AUTH_SIGN_UP must be/);
  // Any address that is not this machine counts as hosted, also without https.
  refused({ BETTER_AUTH_URL: "http://192.168.1.20:3000", BETTER_AUTH_SECRET: composeSecret }, /own/);

  const settings = readAuthSettings(HOSTED_ENV);
  assert.equal(settings.signUpOpen, false);
  assert.equal(settings.forceRateLimit, true);

  // The local stack works with nothing set beyond what compose.yaml gives it.
  const local = readAuthSettings({ BETTER_AUTH_URL: BASE, BETTER_AUTH_SECRET: composeSecret });
  assert.equal(local.signUpOpen, true);
  assert.equal(local.ipHeader, undefined);
});

test("hosted: new accounts are closed unless opened, and existing ones still sign in", async () => {
  await newAccount("closed@example.com"); // made while AUTH_SIGN_UP=open
  const body = { name: "x", email: "late@example.com", password: PASSWORD };
  const res = await visit("/sign-up/email", body);
  assert.equal(res.status, 400);
  // The sign-in form shows its own text for this code.
  assert.equal((await res.json()).code, "EMAIL_PASSWORD_SIGN_UP_DISABLED");
  const { rows } = await pool.query('select 1 from auth."user" where email = $1', [body.email]);
  assert.equal(rows.length, 0);
  assert.equal((await signIn("closed@example.com")).status, 200);
});

test("hosted: one visitor at the limit does not block another", async () => {
  await newAccount("visitor@example.com");
  const from = newAddress();
  const statuses = [];
  for (let i = 0; i < 4; i++) statuses.push((await guess(`nobody${i}@example.com`, { from })).status);
  assert.deepEqual(statuses, [401, 401, 401, 429]);
  assert.equal((await signIn("visitor@example.com")).status, 200);
});

test("guesses at one account from many addresses are stopped, but its known browser gets in", async () => {
  const known = await newAccount("owner@example.com");
  const other = await newAccount("other@example.com");
  for (let i = 0; i < MAX_FAILURES; i++) {
    // Another spelling of the address is the same account.
    const res = await guess(i % 2 ? "Owner@Example.com" : "owner@example.com");
    assert.equal(res.status, 401);
  }
  const refused = await signIn("owner@example.com");
  assert.equal(refused.status, 429);
  assert.equal((await refused.json()).code, "TOO_MANY_FAILED_SIGN_INS");

  // Neither another account's cookie nor a changed one opens the owner's.
  assert.equal((await signIn("owner@example.com", { cookie: other })).status, 429);
  const forged = known.replace(/=.*/, "=" + "0".repeat(64) + ".x.AAAA");
  assert.equal((await signIn("owner@example.com", { cookie: forged })).status, 429);
  assert.equal((await signIn("other@example.com")).status, 200);

  const res = await signIn("owner@example.com", { cookie: known });
  assert.equal(res.status, 200);
  // The owner getting in must not give the guesser a fresh start.
  assert.equal((await guess("owner@example.com")).status, 429);

  // A known browser has a limit of its own.
  const cookie = knownBrowser(res);
  for (let i = 0; i < MAX_FAILURES; i++) {
    assert.equal((await guess("owner@example.com", { cookie })).status, 401);
  }
  assert.equal((await signIn("owner@example.com", { cookie })).status, 429);
});

test("an address without an account is limited the same way", async () => {
  await failUntilLimit("nobody@example.com");
  assert.equal((await guess("nobody@example.com")).status, 429);
});

test("guesses sent at the same time are all counted", async () => {
  await newAccount("parallel@example.com");
  const all = await Promise.all(Array.from({ length: 30 }, () => guess("parallel@example.com")));
  const count = (status: number) => all.filter((res) => res.status === status).length;
  assert.deepEqual([count(401), count(429)], [MAX_FAILURES, 30 - MAX_FAILURES]);
});

test("the wait ends, and signing in clears the count", async () => {
  await newAccount("wait@example.com");
  await failUntilLimit("wait@example.com");
  const passTime = (ms: number) =>
    pool.query('update auth."signInFailure" set "lastTry" = "lastTry" - $1::bigint', [ms]);
  await passTime(WINDOW_MS - 60_000);
  assert.equal((await signIn("wait@example.com")).status, 429); // and does not restart the wait
  await passTime(60_000);
  assert.equal((await signIn("wait@example.com")).status, 200);
  await failUntilLimit("wait@example.com"); // a full set of tries again
});

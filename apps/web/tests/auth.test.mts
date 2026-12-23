// Sign-in against a real Postgres. Needs AUTH_TEST_DATABASE_URL: an empty, throwaway database.
import assert from "node:assert/strict";
import { after, before, test } from "node:test";

import { getMigrations } from "better-auth/db/migration";
import { createLocalJWKSet, jwtVerify } from "jose";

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

before(async () => {
  // A table of the same name in `public` must be left alone.
  await pool.query('create table public."user" (decoy int)');
  await (await getMigrations(auth.options)).runMigrations();
});
after(() => pool.end());

test("the tables are in their own schema, and a second migration changes nothing", async () => {
  const { rows } = await pool.query(
    "select table_name from information_schema.tables where table_schema = 'auth' order by 1",
  );
  assert.deepEqual(
    rows.map((r) => r.table_name),
    ["account", "jwks", "rateLimit", "session", "user", "verification"],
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

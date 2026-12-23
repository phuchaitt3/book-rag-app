import { betterAuth } from "better-auth";
import { nextCookies, toNextJsHandler } from "better-auth/next-js";
import { jwt } from "better-auth/plugins";
import { PostgresDialect } from "kysely";
import { Pool } from "pg";

// Sign-in (ADR 0006). Server only: never import this file from a client component.

// Who the API's tokens are for. The API refuses a token made for anyone else.
export const API_AUDIENCE = "book-rag-api";
// Better Auth's tables have their own Postgres schema, so Alembic (which compares only
// `public`) never sees them and cannot drop them.
export const AUTH_SCHEMA = "auth";

type Env = Record<string, string | undefined>;

function required(env: Env, name: string): string {
  const value = env[name];
  if (!value) throw new Error(`${name} is not set (see .env.example)`);
  return value;
}

/** The API's URL names a Python driver (`postgresql+asyncpg://`), which `pg` does not know. */
export const toPgUrl = (url: string) => url.replace(/^postgresql\+\w+:/, "postgresql:");

export function createAuth(env: Env = process.env, databaseUrl = required(env, "DATABASE_URL")) {
  const pool = new Pool({ connectionString: toPgUrl(databaseUrl), max: 5 });
  // The header our own proxy sets with the visitor's address. Unset, no header is trusted and
  // all visitors share one sign-in limit: a header a visitor can write would let a password
  // guesser look like a new visitor on each try.
  const ipHeader = env.AUTH_CLIENT_IP_HEADER;
  const auth = betterAuth({
    baseURL: required(env, "BETTER_AUTH_URL"),
    secret: required(env, "BETTER_AUTH_SECRET"),
    database: {
      dialect: new PostgresDialect({ pool }),
      type: "postgres",
      schemaName: AUTH_SCHEMA,
    },
    emailAndPassword: { enabled: true, minPasswordLength: 12 },
    // In the database, not in memory: several copies of the web app must share the counters.
    rateLimit: {
      storage: "database",
      ...(env.AUTH_RATE_LIMIT === "on" ? { enabled: true } : {}),
    },
    advanced: { ipAddress: { ipAddressHeaders: ipHeader ? [ipHeader] : [] } },
    plugins: [
      jwt({
        jwt: {
          audience: API_AUDIENCE,
          expirationTime: "15m",
          // The default is the whole user record. The API needs only the id, which is `sub`.
          definePayload: () => ({}),
        },
      }),
      nextCookies(), // must stay last
    ],
  });
  return { auth, pool };
}

let handlers: ReturnType<typeof toNextJsHandler> | undefined;

/** Built on the first request, so `next build` needs no secret and no database. */
export const authHandlers = () => (handlers ??= toNextJsHandler(createAuth().auth));

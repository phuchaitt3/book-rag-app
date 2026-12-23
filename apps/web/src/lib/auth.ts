import { betterAuth } from "better-auth";
import { nextCookies, toNextJsHandler } from "better-auth/next-js";
import { jwt } from "better-auth/plugins";
import { PostgresDialect } from "kysely";
import { Pool } from "pg";

import { accountLimit } from "./account-limit.ts";
import { type Env, readAuthSettings, required } from "./auth-settings.ts";

// Sign-in (ADR 0006). Server only: never import this file from a client component.

// Who the API's tokens are for. The API refuses a token made for anyone else.
export const API_AUDIENCE = "book-rag-api";
// Better Auth's tables have their own Postgres schema, so Alembic (which compares only
// `public`) never sees them and cannot drop them.
export const AUTH_SCHEMA = "auth";

/** The API's URL names a Python driver (`postgresql+asyncpg://`), which `pg` does not know. */
export const toPgUrl = (url: string) => url.replace(/^postgresql\+\w+:/, "postgresql:");

export function createAuth(env: Env = process.env, databaseUrl = required(env, "DATABASE_URL")) {
  const settings = readAuthSettings(env); // first: a refused setting must not leave a pool open
  const pool = new Pool({ connectionString: toPgUrl(databaseUrl), max: 5 });
  const auth = betterAuth({
    baseURL: settings.baseURL,
    secret: settings.secret,
    database: {
      dialect: new PostgresDialect({ pool }),
      type: "postgres",
      schemaName: AUTH_SCHEMA,
    },
    emailAndPassword: {
      enabled: true,
      minPasswordLength: 12,
      disableSignUp: !settings.signUpOpen,
    },
    // In the database, not in memory: several copies of the web app must share the counters.
    rateLimit: {
      storage: "database",
      ...(settings.forceRateLimit ? { enabled: true } : {}),
    },
    advanced: { ipAddress: { ipAddressHeaders: settings.ipHeader ? [settings.ipHeader] : [] } },
    plugins: [
      jwt({
        jwt: {
          audience: API_AUDIENCE,
          expirationTime: "15m",
          // The default is the whole user record. The API needs only the id, which is `sub`.
          definePayload: () => ({}),
        },
      }),
      accountLimit(pool),
      nextCookies(), // must stay last
    ],
  });
  return { auth, pool };
}

let handlers: ReturnType<typeof toNextJsHandler> | undefined;

/** Built on the first request, so `next build` needs no secret and no database. */
export const authHandlers = () => (handlers ??= toNextJsHandler(createAuth().auth));

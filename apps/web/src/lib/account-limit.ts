import { createHash, randomUUID } from "node:crypto";

import type { BetterAuthPlugin } from "better-auth";
import { APIError, createAuthMiddleware } from "better-auth/api";
import type { Pool } from "pg";

// A second sign-in limit, per account, for guesses at one account from many addresses (ADR 0006).
// Better Auth's own limit counts per visitor address only.
//
// A plain lock per account would let anyone lock the owner out. So a browser that has signed in
// to the account before carries a signed cookie and has its own count; all other browsers share
// one (OWASP, "Slow Down Online Guessing Attacks with Device Cookies").

export const MAX_FAILURES = 10;
// 10 per 10 minutes is about 60 an hour; OWASP ASVS 4.0.3 (2.2.1) allows at most 100.
export const WINDOW_MS = 10 * 60 * 1000;
const COOKIE = "known_device";
const COOKIE_MAX_AGE = 180 * 24 * 60 * 60;
const TABLE = 'auth."signInFailure"';

// Hashed, because people sometimes type a password into the email field. Lower case, as Better
// Auth looks the account up.
const accountOf = (email: string) =>
  createHash("sha256").update(email.toLowerCase()).digest("hex");

/** Counts one try. False when the limit is reached; a refused try does not extend the wait. */
async function countTry(pool: Pool, key: string): Promise<boolean> {
  const now = Date.now();
  // One statement, so parallel guesses cannot all pass before the first is counted.
  const { rows } = await pool.query(
    `insert into ${TABLE} as f (id, key, count, "lastTry") values ($1, $2, 1, $3)
     on conflict (key) do update
       set count = case when f."lastTry" <= $4 then 1 else f.count + 1 end, "lastTry" = $3
       where f."lastTry" <= $4 or f.count < $5
     returning count`,
    [randomUUID(), key, now, now - WINDOW_MS, MAX_FAILURES],
  );
  if (rows[0]?.count === 1) {
    await pool.query(`delete from ${TABLE} where "lastTry" <= $1`, [now - WINDOW_MS]);
  }
  return rows.length > 0;
}

type Context = Parameters<Parameters<typeof createAuthMiddleware>[0]>[0];

const cookieOf = (ctx: Context) =>
  ctx.context.createAuthCookie(COOKIE, { maxAge: COOKIE_MAX_AGE });

async function counterKey(ctx: Context, account: string): Promise<string> {
  const value = await ctx.getSignedCookie(cookieOf(ctx).name, ctx.context.secret);
  // The cookie names the account it was issued for: one from another account counts for nothing.
  return value && value.startsWith(`${account}.`) ? `device|${value}` : `account|${account}`;
}

export const accountLimit = (pool: Pool) =>
  ({
    id: "account-limit",
    schema: {
      signInFailure: {
        fields: {
          key: { type: "string", required: true, unique: true },
          count: { type: "number", required: true },
          lastTry: { type: "number", bigint: true, required: true },
        },
      },
    },
    hooks: {
      before: [
        {
          matcher: (ctx) => ctx.path === "/sign-in/email",
          handler: createAuthMiddleware(async (ctx) => {
            const email: unknown = ctx.body?.email;
            if (typeof email !== "string") return; // the sign-in route refuses it itself
            const account = accountOf(email);
            // Counted before the password is checked and cleared on success. An address without
            // an account is counted too, so the limit does not tell which accounts exist.
            if (await countTry(pool, await counterKey(ctx, account))) return;
            ctx.context.logger.warn(`Sign-in limit reached for account ${account.slice(0, 12)}`);
            throw new APIError("TOO_MANY_REQUESTS", {
              code: "TOO_MANY_FAILED_SIGN_INS",
              message: "Too many failed tries for this account. Wait 10 minutes and try again.",
            });
          }),
        },
      ],
      after: [
        {
          matcher: (ctx) => ctx.path === "/sign-in/email" || ctx.path === "/sign-up/email",
          handler: createAuthMiddleware(async (ctx) => {
            const user = ctx.context.newSession?.user;
            if (!user) return;
            const account = accountOf(user.email);
            await pool.query(`delete from ${TABLE} where key = $1`, [
              await counterKey(ctx, account),
            ]);
            const cookie = cookieOf(ctx);
            await ctx.setSignedCookie(
              cookie.name,
              `${account}.${randomUUID()}`,
              ctx.context.secret,
              cookie.attributes,
            );
          }),
        },
      ],
    },
  }) satisfies BetterAuthPlugin;

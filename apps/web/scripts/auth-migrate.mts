// Creates or updates Better Auth's tables. Run it before the web app starts: `pnpm auth:migrate`.
import { getMigrations } from "better-auth/db/migration";

import { createAuth } from "../src/lib/auth.ts";

// Like Alembic, use the direct connection when there is one: table changes do not belong
// behind a connection pooler.
const { auth, pool } = createAuth(
  process.env,
  process.env.DATABASE_URL_UNPOOLED || process.env.DATABASE_URL,
);
const { toBeCreated, toBeAdded, runMigrations } = await getMigrations(auth.options);
await runMigrations();
console.log(`auth tables: ${toBeCreated.length} created, ${toBeAdded.length} changed`);
await pool.end();

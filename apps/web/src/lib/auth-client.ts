"use client";

import { jwtClient } from "better-auth/client/plugins";
import { createAuthClient } from "better-auth/react";

export const authClient = createAuthClient({ plugins: [jwtClient()] });

// The API's token, kept in memory only (never in localStorage, where any injected script could
// read it later). The promise is cached, so calls made together share one request.
let cached: { token: Promise<string>; renewAt: number } | null = null;
const RENEW_AFTER_MS = 14 * 60 * 1000; // the token lives 15 minutes (lib/auth.ts)

export function apiToken(): Promise<string> {
  if (cached && Date.now() < cached.renewAt) return cached.token;
  const token = authClient.token().then(({ data, error }) => {
    if (!data) throw new Error(error?.status === 401 ? "please sign in again" : "could not reach sign-in");
    return data.token;
  });
  const entry = { token, renewAt: Date.now() + RENEW_AFTER_MS };
  cached = entry;
  token.catch(() => {
    if (cached === entry) cached = null; // a failure is not remembered
  });
  return token;
}

export function forgetApiToken() {
  cached = null;
}

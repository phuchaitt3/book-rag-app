// The sign-in settings, checked before anything is served (ADR 0006). The rule: a forgotten
// setting stops sign-in or closes access; it never opens it.

export type Env = Record<string, string | undefined>;

// The fallback in compose.yaml. Anyone can read it in this public repository, so whoever knows it
// could forge login cookies on a copy that uses it.
export const LOCAL_ONLY_SECRET = "local-only-secret-never-use-when-hosted";
const MIN_SECRET_LENGTH = 32;
const LOCAL_HOSTS = ["localhost", "127.0.0.1", "[::1]"];

export function required(env: Env, name: string): string {
  const value = env[name];
  if (!value) throw new Error(`${name} is not set (see .env.example)`);
  return value;
}

export function readAuthSettings(env: Env) {
  const baseURL = required(env, "BETTER_AUTH_URL");
  const secret = required(env, "BETTER_AUTH_SECRET");
  // Not NODE_ENV: a production build run on a laptop sets that too.
  const hosted = !LOCAL_HOSTS.includes(new URL(baseURL).hostname);
  // The header our own proxy sets with the visitor's address. Unset, no header is trusted: one a
  // visitor can write would let a password guesser look like a new visitor on each try.
  const ipHeader = env.AUTH_CLIENT_IP_HEADER || undefined;
  const signUp = env.AUTH_SIGN_UP || (hosted ? "closed" : "open");
  if (signUp !== "open" && signUp !== "closed") {
    throw new Error('AUTH_SIGN_UP must be "open" or "closed"');
  }

  if (hosted) {
    if (secret === LOCAL_ONLY_SECRET || secret.length < MIN_SECRET_LENGTH) {
      throw new Error(
        `BETTER_AUTH_SECRET must be your own random value of at least ${MIN_SECRET_LENGTH} ` +
          "characters when BETTER_AUTH_URL is not a local address",
      );
    }
    if (!ipHeader) {
      throw new Error(
        "AUTH_CLIENT_IP_HEADER is not set. Without it all visitors share one sign-in limit, so " +
          "one person could block sign-in for everyone",
      );
    }
  }
  return {
    baseURL,
    secret,
    ipHeader,
    signUpOpen: signUp === "open",
    // Better Auth turns its limits on by NODE_ENV; a hosted copy must not depend on that.
    forceRateLimit: hosted || env.AUTH_RATE_LIMIT === "on",
  };
}

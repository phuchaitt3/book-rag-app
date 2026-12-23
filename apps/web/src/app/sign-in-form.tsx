"use client";

import { type FormEvent, useId, useState } from "react";

import { authClient } from "@/lib/auth-client";

const MIN_PASSWORD = 12; // the server enforces it (lib/auth.ts)
const inputClass =
  "rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700";

function messageFor(error: { status: number; code?: string; message?: string }): string {
  if (error.code === "EMAIL_PASSWORD_SIGN_UP_DISABLED") {
    return "This site does not take new accounts right now.";
  }
  // Two limits answer 429: the short one per visitor, and the one per account
  // (TOO_MANY_FAILED_SIGN_INS, lib/account-limit.ts), whose message names the longer wait.
  if (error.status === 429 && error.code !== "TOO_MANY_FAILED_SIGN_INS") {
    return "Too many tries. Wait a few seconds and try again.";
  }
  return error.message ?? "Sign-in failed.";
}

function EyeIcon({ crossed }: { crossed: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.75}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className="size-5"
    >
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z" />
      <circle cx="12" cy="12" r="3" />
      {crossed && <path d="M4 4l16 16" />}
    </svg>
  );
}

export function SignInForm() {
  const passwordId = useId();
  const [creating, setCreating] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    setBusy(true);
    setError(null);
    try {
      const result = creating
        ? await authClient.signUp.email({ email, password, name: email.split("@")[0] })
        : await authClient.signIn.email({ email, password });
      if (result.error) {
        setError(messageFor(result.error));
      }
    } catch {
      setError("Sign-in is not reachable right now.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex max-w-sm flex-col gap-4">
      <h2 className="text-xl font-medium">{creating ? "Create an account" : "Sign in"}</h2>
      <label className="flex flex-col gap-1 text-sm">
        Email
        <input name="email" type="email" autoComplete="email" required className={inputClass} />
      </label>
      {/* Not one <label> around everything: the button's name would join the field's. */}
      <div className="flex flex-col gap-1 text-sm">
        <label htmlFor={passwordId}>Password</label>
        <div className="relative">
          {/* As plain text the browser would spell-check it, which can send it to a server.
              Edge draws its own eye (::-ms-reveal), so that one is hidden. */}
          <input
            id={passwordId}
            name="password"
            type={showPassword ? "text" : "password"}
            autoComplete={creating ? "new-password" : "current-password"}
            autoCapitalize="none"
            spellCheck={false}
            minLength={creating ? MIN_PASSWORD : undefined}
            aria-describedby={creating ? `${passwordId}-hint` : undefined}
            required
            className={`${inputClass} w-full pr-11 [&::-ms-reveal]:hidden`}
          />
          <button
            type="button"
            onClick={() => setShowPassword(!showPassword)}
            aria-label={showPassword ? "Hide password" : "Show password"}
            title={showPassword ? "Hide password" : "Show password"}
            className="absolute inset-y-0 right-0 flex w-11 items-center justify-center rounded text-zinc-500 hover:text-foreground"
          >
            <EyeIcon crossed={showPassword} />
          </button>
        </div>
        {creating && (
          <span id={`${passwordId}-hint`} className="text-zinc-500">
            At least {MIN_PASSWORD} characters.
          </span>
        )}
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      <button
        type="submit"
        disabled={busy}
        className="rounded bg-foreground px-4 py-2 text-background disabled:opacity-50"
      >
        {creating ? "Create account" : "Sign in"}
      </button>
      <button
        type="button"
        onClick={() => {
          setCreating(!creating);
          setShowPassword(false);
          setError(null);
        }}
        className="self-start text-sm underline"
      >
        {creating ? "I already have an account" : "Create an account"}
      </button>
    </form>
  );
}

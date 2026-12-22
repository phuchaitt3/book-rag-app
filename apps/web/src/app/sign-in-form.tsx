"use client";

import { type FormEvent, useState } from "react";

import { authClient } from "@/lib/auth-client";

const MIN_PASSWORD = 12; // the server enforces it (lib/auth.ts)
const inputClass =
  "rounded border border-zinc-300 bg-transparent px-3 py-2 dark:border-zinc-700";

export function SignInForm() {
  const [creating, setCreating] = useState(false);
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
        setError(
          result.error.status === 429
            ? "Too many tries. Wait a few seconds and try again."
            : (result.error.message ?? "Sign-in failed."),
        );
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
      <label className="flex flex-col gap-1 text-sm">
        Password
        <input
          name="password"
          type="password"
          autoComplete={creating ? "new-password" : "current-password"}
          minLength={creating ? MIN_PASSWORD : undefined}
          required
          className={inputClass}
        />
        {creating && <span className="text-zinc-500">At least {MIN_PASSWORD} characters.</span>}
      </label>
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
          setError(null);
        }}
        className="self-start text-sm underline"
      >
        {creating ? "I already have an account" : "Create an account"}
      </button>
    </form>
  );
}

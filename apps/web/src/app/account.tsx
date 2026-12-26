"use client";

import { type ReactNode, useEffect, useState } from "react";

import { authClient, forgetApiToken } from "@/lib/auth-client";

import { Library } from "./library";
import { SignInForm } from "./sign-in-form";

/** The sign-in form, or the signed-in user's library. */
export function Account() {
  const { data, isPending, error } = authClient.useSession();
  if (data) {
    // The key starts everything below afresh when the user changes, so nothing of one user's
    // library stays on screen for the next.
    return (
      <SignedIn key={data.user.id} email={data.user.email}>
        <Library />
      </SignedIn>
    );
  }
  if (isPending) return <p className="text-sm text-zinc-500">Checking sign-in…</p>;
  return (
    <>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          Sign-in is not reachable right now.
        </p>
      )}
      <SignInForm />
    </>
  );
}

function SignedIn({ email, children }: { email: string; children: ReactNode }) {
  const [error, setError] = useState<string | null>(null);
  useEffect(() => forgetApiToken, []); // on leaving: the next user must not get this token

  async function signOut() {
    const result = await authClient.signOut();
    if (result.error) setError("could not sign out; try again");
  }

  return (
    <>
      <div className="flex items-center justify-between gap-4 text-sm">
        <span className="truncate text-zinc-600 dark:text-zinc-400">Signed in as {email}</span>
        <button type="button" onClick={signOut} className="shrink-0 underline">
          Sign out
        </button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-600">
          {error}
        </p>
      )}
      {children}
    </>
  );
}

import { apiToken, forgetApiToken } from "@/lib/auth-client";

import type { components, paths } from "./schema";

// The types in ./schema.d.ts are generated from the API's OpenAPI document (ADR 0007).
// After an API change, run `pnpm gen:api` from the repository root.

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** Calls the API as the signed-in user (ADR 0006). */
export async function apiFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const send = async () => {
    const headers = new Headers(init.headers);
    headers.set("Authorization", `Bearer ${await apiToken()}`);
    return fetch(`${API_URL}${path}`, { ...init, headers });
  };
  const res = await send();
  if (res.status !== 401) return res;
  forgetApiToken(); // expired while the computer slept, or the signing key changed: try once more
  return send();
}

// Route paths as the API declares them. `satisfies keyof paths` makes a route the API no longer
// has fail to compile; those with a parameter are filled in by the helpers below.
export const routes = {
  healthz: "/healthz",
  readyz: "/readyz",
  books: "/books",
  book: "/books/{book_id}",
  ingestionJob: "/ingestion-jobs/{job_id}",
  chat: "/chat",
} as const satisfies Record<string, keyof paths>;

export const bookPath = (bookId: string) =>
  routes.book.replace("{book_id}", encodeURIComponent(bookId));

export const ingestionJobPath = (jobId: string) =>
  routes.ingestionJob.replace("{job_id}", encodeURIComponent(jobId));

type Schemas = components["schemas"];

export type Book = Schemas["BookOut"];
export type UploadedBook = Schemas["UploadedBook"];
export type IngestionProgress = Schemas["IngestionProgress"];
export type ChatRequest = Schemas["MultiChatRequest"];
// POST /chat accepts 1 to 10 books (docs/design/multi-book-chat.md).
export const MAX_CHAT_BOOKS = 10;
export type Citation = Schemas["Citation"];

// The chat answer is a stream of server-sent events: `citations` once, then many `token`,
// then `done`, or `error` if the model fails part-way.
export type ChatEvent =
  | { event: "citations"; data: Citation[] }
  | { event: "token"; data: Schemas["TokenEvent"] }
  | { event: "done"; data: Schemas["DoneEvent"] }
  | { event: "error"; data: Schemas["ErrorEvent"] };

"use client";

import { useCallback, useEffect, useState } from "react";

import { type Book, MAX_CHAT_BOOKS, apiFetch, bookPath, routes } from "@/api/client";
import { deleteBook } from "@/lib/delete-book";

import { Chat } from "./chat";
import { UploadForm } from "./upload-form";

export function Library() {
  const [books, setBooks] = useState<Book[]>([]);
  const [selected, setSelected] = useState<string[]>([]);
  const [deleting, setDeleting] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await apiFetch(routes.books);
      if (!res.ok) throw new Error(`could not list books (${res.status})`);
      const list: Book[] = await res.json();
      setBooks(list);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- loading the list on mount
    void load();
  }, [load]);

  const chosen = books.filter((b) => selected.includes(b.id));

  const toggle = (id: string) =>
    setSelected((ids) =>
      ids.includes(id)
        ? ids.filter((x) => x !== id)
        : ids.length < MAX_CHAT_BOOKS
          ? [...ids, id]
          : ids,
    );

  // Also offered while the book is being processed: the worker stops at its next step (#537).
  const remove = async (book: Book) => {
    setError(null);
    setDeleting((ids) => [...ids, book.id]);
    const outcome = await deleteBook(
      book,
      (question) => window.confirm(question),
      (id) => apiFetch(bookPath(id), { method: "DELETE" }),
    );
    setDeleting((ids) => ids.filter((x) => x !== book.id));
    if (outcome.status === "failed") setError(outcome.message);
    if (outcome.status !== "deleted") return;
    setBooks((all) => all.filter((b) => b.id !== book.id));
    // The chat is keyed by the selected books, so this also closes a chat about this one.
    setSelected((ids) => ids.filter((x) => x !== book.id));
  };

  return (
    <div className="flex flex-col gap-8">
      <UploadForm onUploaded={load} />
      <section className="flex flex-col gap-2">
        <h2 className="text-lg font-medium">Books</h2>
        <p className="text-sm text-zinc-500">
          Pick one or more (up to {MAX_CHAT_BOOKS}) to ask a question across them.
        </p>
        {error && (
          <p className="text-sm text-red-600" role="alert">
            {error}
          </p>
        )}
        {books.length === 0 && !error && (
          <p className="text-sm text-zinc-500">No books yet. Upload a text PDF to start.</p>
        )}
        <ul className="flex flex-col gap-1">
          {books.map((b) => (
            <li key={b.id} className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => toggle(b.id)}
                aria-pressed={selected.includes(b.id)}
                className="flex-1 rounded px-2 py-1 text-left hover:bg-zinc-100 aria-pressed:bg-zinc-200 dark:hover:bg-zinc-800 dark:aria-pressed:bg-zinc-700"
              >
                {b.title}
                {b.page_count != null && (
                  <span className="text-sm text-zinc-500"> · {b.page_count} pages</span>
                )}
              </button>
              <button
                type="button"
                onClick={() => void remove(b)}
                disabled={deleting.includes(b.id)}
                aria-label={`Delete ${b.title}`}
                className="rounded px-2 py-1 text-sm text-red-600 hover:bg-red-50 disabled:opacity-50 dark:hover:bg-red-950"
              >
                {deleting.includes(b.id) ? "Deleting…" : "Delete"}
              </button>
            </li>
          ))}
        </ul>
      </section>
      {chosen.length > 0 && <Chat key={chosen.map((b) => b.id).join(",")} books={chosen} />}
    </div>
  );
}

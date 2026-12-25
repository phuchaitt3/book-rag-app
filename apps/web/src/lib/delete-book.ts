import type { Book } from "@/api/client";

export type DeleteOutcome =
  | { status: "deleted" }
  | { status: "cancelled" }
  | { status: "failed"; message: string };

/**
 * Asks the reader, then deletes the book. The question box and the request are passed in, so a
 * test can run this without a browser.
 */
export async function deleteBook(
  book: Pick<Book, "id" | "title">,
  ask: (question: string) => boolean,
  send: (bookId: string) => Promise<Response>,
): Promise<DeleteOutcome> {
  const sure = ask(`Delete “${book.title}”? The book and its PDF are removed. This cannot be undone.`);
  if (!sure) return { status: "cancelled" };
  const failed = (reason: string): DeleteOutcome => ({
    status: "failed",
    message: `Could not delete “${book.title}”: ${reason}`,
  });
  try {
    const res = await send(book.id);
    // 404: it is already gone, for example deleted in another tab. That is what was asked for.
    return res.ok || res.status === 404
      ? { status: "deleted" }
      : failed(`request failed (${res.status})`);
  } catch (e) {
    return failed(e instanceof Error ? e.message : String(e));
  }
}

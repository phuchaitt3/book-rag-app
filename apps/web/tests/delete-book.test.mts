// Deleting a book from the page: the question, a delete that works and one that fails.
import assert from "node:assert/strict";
import { test } from "node:test";

import { deleteBook } from "../src/lib/delete-book.ts";

const book = { id: "b1", title: "Sách thử" };
const yes = () => true;
const answer = (status: number) => async () => new Response(null, { status });

test("the question names the book and says it cannot be undone; no deletes nothing", async () => {
  const questions: string[] = [];
  const sent: string[] = [];
  const outcome = await deleteBook(
    book,
    (question) => {
      questions.push(question);
      return false;
    },
    async (id) => {
      sent.push(id);
      return new Response(null, { status: 204 });
    },
  );
  assert.equal(outcome.status, "cancelled");
  assert.deepEqual(sent, []);
  assert.equal(questions.length, 1);
  assert.match(questions[0], /Sách thử/);
  assert.match(questions[0], /cannot be undone/);
});

test("yes deletes that book", async () => {
  const sent: string[] = [];
  const outcome = await deleteBook(book, yes, async (id) => {
    sent.push(id);
    return new Response(null, { status: 204 });
  });
  assert.deepEqual(outcome, { status: "deleted" });
  assert.deepEqual(sent, ["b1"]);
});

test("a book that is already gone counts as deleted", async () => {
  assert.deepEqual(await deleteBook(book, yes, answer(404)), { status: "deleted" });
});

test("a refused or unsent request is a failure that names the book and the reason", async () => {
  const refused = await deleteBook(book, yes, answer(500));
  assert.ok(refused.status === "failed");
  assert.match(refused.message, /Sách thử.*500/);

  const offline = await deleteBook(book, yes, async () => {
    throw new TypeError("Failed to fetch");
  });
  assert.ok(offline.status === "failed");
  assert.match(offline.message, /Sách thử.*Failed to fetch/);
});

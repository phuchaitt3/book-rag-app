"""The prompts under test. Each arm turns (question, chunks) into the messages the model gets."""

from collections.abc import Callable, Sequence

from book_rag.providers import Message
from book_rag.retrieval import RetrievedChunk
from book_rag_api.prompts import build_messages

BOOK = "Việt Nam sử lược, Quyển I"

# Copied from prompts.py at e0bb10a^ (the commit before the guard, PR #240).
OLD_SYSTEM = (
    "You answer questions about one book using only the numbered passages you are given. "
    "Cite the passages you use with their number in square brackets, like [1] or [2][3]. "
    "If the passages do not contain the answer, say so plainly instead of guessing. "
    "Answer in the language of the question."
)

Arm = Callable[[str, Sequence[RetrievedChunk]], list[Message]]


def old(question: str, chunks: Sequence[RetrievedChunk]) -> list[Message]:
    parts = []
    for n, c in enumerate(chunks, start=1):
        place = ", ".join(
            p for p in (c.section_path, f"page {c.page}" if c.page is not None else None) if p
        )
        parts.append(f"[{n}] ({place})\n{c.text}" if place else f"[{n}]\n{c.text}")
    passages = "\n\n".join(parts)
    user = f"Book: {BOOK}\n\nPassages:\n{passages}\n\nQuestion: {question}"
    return [Message("system", OLD_SYSTEM), Message("user", user)]


def current(question: str, chunks: Sequence[RetrievedChunk]) -> list[Message]:
    return build_messages(question, BOOK, chunks)


ARMS: dict[str, Arm] = {"old": old, "current": current}

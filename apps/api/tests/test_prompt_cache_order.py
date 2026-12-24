"""The prompt keeps its fixed text in front, so a model server can reuse it (#493).

A prompt cache reuses only an identical start: text that changes per request must come after
everything that does not.
"""

from uuid import uuid4

from book_rag.providers import Message
from book_rag.retrieval import RetrievedChunk
from book_rag_api.prompts import MULTI_BOOK_SYSTEM_PROMPT, SYSTEM_PROMPT, build_messages

CHUNKS = [RetrievedChunk(id=uuid4(), text=f"text {i}", page=i, section_path=None) for i in (1, 2)]
HISTORY = [Message("user", "earlier question"), Message("assistant", "earlier answer")]


def test_the_system_message_is_the_same_for_every_request() -> None:
    first = build_messages("q1?", "Book A", CHUNKS[:1])
    second = build_messages("q2?", "Book B", CHUNKS[1:], HISTORY)
    assert first[0] == second[0] == Message("system", SYSTEM_PROMPT)

    several = build_messages("q1?", "", CHUNKS, book_titles={uuid4(): "Book A"})
    assert several[0] == Message("system", MULTI_BOOK_SYSTEM_PROMPT)


def test_question_and_history_come_after_the_passages() -> None:
    plain = build_messages("q1?", "Book A", CHUNKS)[1].content
    later = build_messages("another?", "Book A", CHUNKS, HISTORY)[1].content
    fixed = plain[: plain.index("</passages>") + len("</passages>")]
    assert fixed.startswith("Book: Book A\n\n<passages>\n")
    assert "q1?" not in fixed
    assert later.startswith(fixed)

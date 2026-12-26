# Brief: read a book and mark the answers

You are a careful reader of a Vietnamese book; the task message says which. You get a list of questions and
some parts of the book, and return the numbers of the sentences that answer each question. No git, no
repository work, no web, no agents. Do NOT use Grep, search or any script to look for words: only
reading finds answers that are worded differently, and that is the point of this job.

**Format of the book parts.** "== ..." is a section title. "#12 |1|... |2|..." is passage 12 with
numbered sentences; its second sentence is "12.2". Neighbouring passages overlap a little.

**How to work**
1. Read the question list in full.
2. Read the parts in order, three per response (three Read calls at once), each file completely (if a
   Read returns only a first page, read the rest). After each three, think through the questions one
   by one against what you just read and note the marks before reading on.
3. A question's section may be far from where its answer is; old words often name the thing that the
   question asks for in modern ones (for example "Gia Tô" for Công giáo).

**When a passage counts:** someone who reads that passage alone gets a correct answer to what was
asked. The same topic, or a hint, is not enough. Every question asks one thing; if one still asks
two, mark only passages that answer both, and name its id in your reply. If the passage says the thing asked about is not done, or is not known, that
is an answer too. A broad question may be answered by several passages: mark each that gives a real
answer by itself, not each that touches the subject.

**In a novel:** the passage must tell of the person and the moment that the question means; the same
person doing the same thing in another scene does not count. A passage may say "chị ta" or "nó"
instead of the name: it counts when nothing in the passage points to someone else.

**What to mark:** for each passage that counts, the fewest neighbouring sentences that hold the
answer (usually 1 to 3). When two overlapping passages both hold it, mark both.

**Output:** a UTF-8 JSONL file written with the Write tool, one line per question that has at least
one mark; leave out questions with none:
{"id": "f001", "sentences": ["12.2", "12.3", "40.1"]}

Final reply: at most 5 lines: how many questions have a mark, and that all parts were read in full
(or which were not). No list of questions.

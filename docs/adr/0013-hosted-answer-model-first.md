# 0013: The first deployment pays a vendor per question for the answer model

**Status:** Accepted   **Date:** 2026-12-24
**Decided by:** agents (the owner still chooses the vendor and approves any spending)   **Confidence:** medium
**Issue:** [#498](https://github.com/phuchaitt3/book-rag-app/issues/498)   **Measurement note:** [llm-hosting-cost.md](../benchmarks/llm-hosting-cost.md)

## Context

[ADR 0003](0003-model-provider-interfaces.md) lets the app use a vendor's model or our own through one interface, but gives no load at which one is better. A question sends about 3,000 tokens of book text and gets about 45 back (measured), so cost is mostly input. A vendor is paid per question; a rented graphics card is paid while it is on, busy or not. No real load is known yet.

## Options considered

- **Vendor, paid per question.** Costs almost nothing at low load and needs no operation. Book text leaves our servers, and the vendor sets limits and can fail.
- **Our own model on a rented graphics card.** Text stays on machines we rent, and the price per question falls with load. We pay for idle time, operate it, and need a second card to survive a failure.
- **Our own small model on processors.** No graphics card to rent. Speed on processors and the 0.5B model's answer quality ([#287](https://github.com/phuchaitt3/book-rag-app/issues/287)) are both unmeasured, so it cannot be chosen now.

## Decision

The first deployment uses a vendor's model, paid per question, through the existing provider interface. Local development keeps running its own model.

## Why

- **Crossing point:** at 0.10 / 0.50 USD per million input / output tokens (Claude Haiku 5.5, gpt-6-luna) a T4 at 0.54 USD an hour costs the same at about **1,670 questions an hour**, 40,000 a day if even. At 1,000 a day the vendor costs about 10 USD a month and the card 389 (calculated from prices of 2026-12-24).
- **Capacity:** one T4 serves about 1,720 questions an hour with the 3B model at one request at a time (measured), about the crossing point itself. Serving more at once raises throughput by up to 60%, but the slowest 5% of answers then take 51 to 66 s.
- The 0.5B model is cheaper above the crossing point (5,840 an hour, measured), but nobody knows whether its answers are good enough.

Assumptions: prices stay near those of 2026-12-24; the vendor counts about as many tokens as the Qwen tokenizer (at 1.5 times as many, the crossing point is 1,110 an hour); answers stay short (970 an hour if every answer has 512 tokens); one card is enough (two double the crossing point). The comparison is of cost, not quality.

## When to change it

Either trigger reopens the decision:

1. **Privacy:** a user or a book's licence requires that the text does not reach a vendor. This decides it at any load.
2. **Load:** the hours in which the card would run average more questions than the crossing point, recalculated with that day's prices, **and** a model we can run passes the answer-quality evaluation. Then measure that model on the card that would be rented.

## Consequences

- Good: no idle cost and no model server to operate; the interface keeps the way back open.
- Bad: book text and questions go to the vendor, which by default may keep them for up to about 30 days (Anthropic, OpenAI). The app must tell its users. Do not use a free tier whose terms allow the text to be used for products, such as Gemini's.
- Bad: an outage, a rate limit or a reached monthly spending cap stops answers; search and citations still work. Before the deployment: an async adapter with error types and retries ([#168](https://github.com/phuchaitt3/book-rag-app/issues/168)), and what a reader gets during an outage ([#517](https://github.com/phuchaitt3/book-rag-app/issues/517)).
- Neutral: the evaluation must run on the vendor's model before its quality is reported.
- Not decided here: the embedder's hosting, and the reranker's ([#187](https://github.com/phuchaitt3/book-rag-app/issues/187)).

## Change log

- 2026-12-24: first version ([#498](https://github.com/phuchaitt3/book-rag-app/issues/498)).
- 2026-12-25: error types and retries moved from #53 to #168, and the reader's side of an outage linked to #517; the decision is unchanged ([#532](https://github.com/phuchaitt3/book-rag-app/issues/532)).

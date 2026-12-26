"""What can go wrong with a hosted answer model, split by whether trying again can help (#168).

`LLMUnavailable` and its subclass are worth another try after a wait. `LLMRefused` and its
subclass are not: the same request gets the same answer until somebody or the next day changes it.
"""

from __future__ import annotations


class LLMError(Exception):
    """The answer model did not give a complete answer."""


class LLMUnavailable(LLMError):
    """A failure that may pass: too many requests this minute, a server error, a lost connection.

    `retry_after` is the wait in seconds the server asked for, if it named one.
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class LLMTimeout(LLMUnavailable, TimeoutError):
    """The server did not reply in time. Also a `TimeoutError`, which the chat route reports as
    "took too long"."""


class LLMRefused(LLMError):
    """A final failure: a wrong key, an unknown model, a request the server does not accept."""


class LLMLimitReached(LLMRefused):
    """The limit for the day, or the spending limit, is used up."""

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after

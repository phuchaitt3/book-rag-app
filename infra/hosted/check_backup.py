"""Check that a backup brings a hosted copy back: one account, one book, the same passages.

    uv run python infra/hosted/check_backup.py before --domain bookrag.localhost --state state.json
    (back up, throw the copy away, start an empty one, restore)
    uv run python infra/hosted/check_backup.py after --domain bookrag.localhost --state state.json

All steps: .github/workflows/hosted-check.yml. `before` makes an account and uploads a book, so use
it on a test copy, never on the real site. The state file holds the test account's password.
"""

from __future__ import annotations

import argparse
import json
import secrets
from pathlib import Path
from typing import Any

from check import Site, ask, check, sign_in, upload

QUESTIONS = 2


def passages(site: Site, token: dict[str, str], book: str) -> list[list[Any]]:
    """The passages found for each question, best first."""
    found = []
    for page in range(QUESTIONS):
        _, events, citations = ask(site, token, book, page)
        check(f"question {page + 1} gets an answer", events[-1] == "done", events)
        check(f"question {page + 1} gets passages", bool(citations), citations)
        found.append([[c["chunk_id"], c["page"]] for c in citations])
    return found


def sign_in_again(site: Site, account: dict[str, str]) -> dict[str, str]:
    """Sign in to an account that exists, and return the header the API wants."""
    status, seen = site.call("POST", "/api/auth/sign-in/email", account)
    check("the account signs in", status == 200, (status, seen))
    status, seen = site.call("GET", "/api/auth/token")
    check("the web app gives a token for the API", status == 200, (status, seen))
    return {"Authorization": f"Bearer {seen['token']}"}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["before", "after"])
    parser.add_argument("--domain", required=True)
    parser.add_argument("--state", required=True, type=Path)
    args = parser.parse_args()
    site = Site(args.domain)

    if args.step == "before":
        account = {
            "email": f"backup-{secrets.token_hex(4)}@example.com",
            "password": secrets.token_hex(16),
        }
        token = sign_in(site, account)
        book, _, _ = upload(site, token, QUESTIONS, 600)
        state = {"account": account, "book": book, "passages": passages(site, token, book)}
        args.state.write_text(json.dumps(state), encoding="utf-8")
        return

    state = json.loads(args.state.read_text(encoding="utf-8"))
    token = sign_in_again(site, state["account"])
    status, seen = site.call("GET", "/backend/books", headers=token)
    check("the account has its book", status == 200 and state["book"] in json.dumps(seen), seen)
    now = passages(site, token, state["book"])
    check("each question finds the same passages in the same order", now == state["passages"],
          {"before": state["passages"], "after": now})  # fmt: skip


if __name__ == "__main__":
    main()

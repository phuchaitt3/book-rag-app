"""Move all books of one owner to a signed-in user, for example once after sign-in is set up:

    python -m book_rag_api.move_books --to <user id> [--from dev-user]

Books uploaded before accounts existed belong to `dev-user`, which nobody can sign in as.
The target must be an existing account, because a mistyped id would hide the books from everyone.
"""

import argparse
import asyncio

from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag_api.auth import DEV_OWNER
from book_rag_api.config import Settings
from book_rag_api.db import create_engine
from book_rag_api.models import Book


class UnknownUser(Exception):
    """No account has the target id."""


async def move_books(engine: AsyncEngine, *, from_owner: str, to_user: str) -> int:
    """Returns how many books moved. All of them move, or none."""
    async with engine.begin() as conn:
        # Better Auth's table (ADR 0006); it does not exist before the web app's first migration.
        has_accounts = await conn.scalar(text("SELECT to_regclass('auth.\"user\"') IS NOT NULL"))
        if not has_accounts or not await conn.scalar(
            text('SELECT EXISTS (SELECT 1 FROM auth."user" WHERE id = :id)'), {"id": to_user}
        ):
            raise UnknownUser(to_user)
        moved = await conn.execute(
            update(Book).where(Book.owner_id == from_owner).values(owner_id=to_user)
        )
        return moved.rowcount


async def run(from_owner: str, to_user: str) -> int:
    engine = create_engine(Settings().database_url)
    try:
        return await move_books(engine, from_owner=from_owner, to_user=to_user)
    finally:
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Move all books of one owner to another user.")
    parser.add_argument("--to", required=True, metavar="USER_ID", help="id of an existing account")
    parser.add_argument("--from", dest="from_owner", default=DEV_OWNER, metavar="OWNER_ID")
    args = parser.parse_args()
    try:
        moved = asyncio.run(run(args.from_owner, args.to))
    except UnknownUser:
        parser.exit(1, f"no account has the id {args.to!r}; no book was moved\n")
    print(f"moved {moved} book(s) from {args.from_owner} to {args.to}")


if __name__ == "__main__":
    main()

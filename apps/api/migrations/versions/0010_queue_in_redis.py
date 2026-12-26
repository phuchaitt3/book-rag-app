"""ingestion_jobs.attempts, and the Procrastinate tables go: the queue is in Redis (#502)

Stop the old workers first. Jobs still waiting are not lost: their rows in `ingestion_jobs` stay,
and the repair loop of the new worker sends them to Redis.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-25 21:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The old worker created these itself, so a database may or may not have them. Tables go first
# (their triggers go with them), then the functions, then the types both used.
DROP_PROCRASTINATE = r"""
DO $$
DECLARE name text;
BEGIN
    FOR name IN
        SELECT c.oid::regclass::text FROM pg_class c
        WHERE c.relnamespace = current_schema()::regnamespace
          AND c.relkind = 'r' AND c.relname LIKE 'procrastinate\_%'
    LOOP
        EXECUTE 'DROP TABLE ' || name || ' CASCADE';
    END LOOP;
    FOR name IN
        SELECT p.oid::regprocedure::text FROM pg_proc p
        WHERE p.pronamespace = current_schema()::regnamespace
          AND p.proname LIKE 'procrastinate\_%'
    LOOP
        EXECUTE 'DROP FUNCTION ' || name || ' CASCADE';
    END LOOP;
    FOR name IN
        SELECT t.oid::regtype::text FROM pg_type t
        WHERE t.typnamespace = current_schema()::regnamespace
          AND t.typtype IN ('e', 'c') AND t.typname LIKE 'procrastinate\_%'
    LOOP
        EXECUTE 'DROP TYPE ' || name || ' CASCADE';
    END LOOP;
END $$
"""


def upgrade() -> None:
    op.add_column(
        "ingestion_jobs", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.execute(DROP_PROCRASTINATE)


def downgrade() -> None:
    # The old worker creates its tables itself (`python -m book_rag_worker init`).
    op.drop_column("ingestion_jobs", "attempts")

"""drop the vector index on chunks.embedding: vectors are searched in Qdrant (ADR 0020, #561)

The vectors stay, so Qdrant can be filled again from here and `VECTOR_STORE=postgres` still works:
Postgres then compares every chunk of the chosen books. It is therefore safe to run this while a
stack still searches in Postgres. Dropping takes a short exclusive lock on `chunks`.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-26 20:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("ix_chunks_embedding_hnsw", table_name="chunks")


def downgrade() -> None:
    # Builds the index again from the stored vectors; blocks uploads meanwhile, not searches.
    op.create_index(
        "ix_chunks_embedding_hnsw",
        "chunks",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_with={"m": 16, "ef_construction": 64},
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )

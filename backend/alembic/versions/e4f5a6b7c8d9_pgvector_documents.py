"""Store document chunks and embeddings in PostgreSQL with pgvector.

Revision ID: e4f5a6b7c8d9
Revises: d3e4f5a6b7c8
"""

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision = "e4f5a6b7c8d9"
down_revision = "d3e4f5a6b7c8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("collection", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("doc_type", sa.String(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("embedding_model", sa.String(), nullable=False),
        sa.Column("embedding_dimensions", sa.Integer(), nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.CheckConstraint(
            "doc_type NOT IN ('resume', 'user_note') OR user_id IS NOT NULL",
            name="ck_document_chunks_private_owner",
        ),
    )
    op.create_index(
        "ix_document_chunks_scope",
        "document_chunks",
        ["collection", "doc_type", "user_id"],
    )
    op.create_index(
        "ix_document_chunks_source", "document_chunks", ["collection", "source"]
    )


def downgrade() -> None:
    op.drop_table("document_chunks")
    # Keep the extension: other tables in this database may also use it.

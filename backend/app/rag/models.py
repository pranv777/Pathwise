"""Document chunks stored in the application's PostgreSQL database."""

from pgvector.sqlalchemy import Vector
from sqlalchemy import CheckConstraint, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.db import Base


class DocumentChunk(Base):
    __tablename__ = "document_chunks"
    __table_args__ = (
        CheckConstraint(
            "doc_type NOT IN ('resume', 'user_note') OR user_id IS NOT NULL",
            name="ck_document_chunks_private_owner",
        ),
        Index("ix_document_chunks_scope", "collection", "doc_type", "user_id"),
        Index("ix_document_chunks_source", "collection", "source"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    collection: Mapped[str] = mapped_column(String, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String, nullable=False)
    doc_type: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=True
    )
    embedding_model: Mapped[str] = mapped_column(String, nullable=False)
    embedding_dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    # Exact search supports Gemini's full dimensions without an ANN index limit.
    embedding: Mapped[list[float]] = mapped_column(Vector(), nullable=False)

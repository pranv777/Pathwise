"""PostgreSQL/pgvector retrieval with explicit ownership and model isolation."""

from __future__ import annotations

import logging
import math
import uuid
from functools import lru_cache
from typing import Any

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_google_genai import GoogleGenerativeAIEmbeddings
from pydantic import SecretStr
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from app.auth.db import SessionLocal
from app.config import settings
from app.rag.models import DocumentChunk

logger = logging.getLogger("rag")
COLLECTION_NAME = "placement_assistant_kb"
USER_SCOPED_TYPES = {"resume", "user_note"}


def get_embeddings() -> GoogleGenerativeAIEmbeddings:
    if not settings.google_api_key:
        raise RuntimeError(
            "GOOGLE_API_KEY is not set. Add it to backend/.env (see .env.example)."
        )
    return GoogleGenerativeAIEmbeddings(
        model=settings.gemini_embedding_model,
        google_api_key=SecretStr(settings.google_api_key),
    )


def _validate_vectors(vectors: list[list[float]]) -> int:
    dimensions = len(vectors[0]) if vectors else 0
    if not dimensions or any(
        len(v) != dimensions
        or not all(math.isfinite(x) for x in v)
        or not any(x != 0 for x in v)
        for v in vectors
    ):
        raise ValueError(
            "Embeddings must be finite, nonzero vectors of equal dimensions"
        )
    return dimensions


class PGVectorStore:
    def __init__(
        self,
        collection: str = COLLECTION_NAME,
        embeddings: Embeddings | None = None,
        embedding_model: str | None = None,
        session_factory: Any = None,
    ):
        self.collection = collection
        self.embedding_model = embedding_model or settings.gemini_embedding_model
        self._embeddings = embeddings
        self.session_factory = session_factory or SessionLocal
        # Cache only embeddings for explicitly shared retrieval. Results still
        # come from PostgreSQL on every search, so edits/deletions remain visible.
        self._shared_query_embedding = lru_cache(maxsize=256)(
            lambda query: tuple(self.embeddings.embed_query(query))
        )

    @property
    def embeddings(self) -> Embeddings:
        if self._embeddings is None:
            self._embeddings = get_embeddings()
        return self._embeddings

    def _scope(self):
        return DocumentChunk.collection == self.collection

    def _shared(self):
        return (
            self._scope(),
            DocumentChunk.user_id.is_(None),
            DocumentChunk.doc_type.not_in(sorted(USER_SCOPED_TYPES)),
        )

    def add_documents(
        self, docs: list[Document], ids: list[str], replace_source: bool = False
    ) -> None:
        if not docs:
            return
        if len(docs) != len(ids):
            raise ValueError("Each document must have an ID")
        for doc in docs:
            if (
                doc.metadata["doc_type"] in USER_SCOPED_TYPES
                and doc.metadata.get("user_id") is None
            ):
                raise ValueError("Private documents require a user_id")
        vectors = self.embeddings.embed_documents([doc.page_content for doc in docs])
        if len(vectors) != len(docs):
            raise ValueError(
                "Embedding provider returned an unexpected number of vectors"
            )
        dimensions = _validate_vectors(vectors)
        rows = [
            {
                "id": id_,
                "collection": self.collection,
                "content": doc.page_content,
                "source": doc.metadata["source"],
                "doc_type": doc.metadata["doc_type"],
                "user_id": doc.metadata.get("user_id"),
                "embedding_model": self.embedding_model,
                "embedding_dimensions": dimensions,
                "embedding": vector,
            }
            for doc, id_, vector in zip(docs, ids, vectors, strict=True)
        ]
        with self.session_factory.begin() as db:
            if replace_source:
                metadata = docs[0].metadata
                # Remove stale trailing chunks when a stable document gets shorter.
                db.execute(
                    delete(DocumentChunk).where(
                        self._scope(),
                        DocumentChunk.source == metadata["source"],
                        DocumentChunk.doc_type == metadata["doc_type"],
                        DocumentChunk.user_id == metadata.get("user_id"),
                        DocumentChunk.id.not_in(ids),
                    )
                )
            stmt = insert(DocumentChunk).values(rows)
            db.execute(
                stmt.on_conflict_do_update(
                    index_elements=[DocumentChunk.id],
                    set_={key: stmt.excluded[key] for key in rows[0] if key != "id"},
                )
            )

    def delete_user_documents(self, user_id: int, doc_type: str) -> None:
        with self.session_factory.begin() as db:
            db.execute(
                delete(DocumentChunk).where(
                    self._scope(),
                    DocumentChunk.user_id == user_id,
                    DocumentChunk.doc_type == doc_type,
                )
            )

    def delete_shared_documents(self, source: str) -> None:
        with self.session_factory.begin() as db:
            db.execute(
                delete(DocumentChunk).where(
                    *self._shared(), DocumentChunk.source == source
                )
            )

    def shared_metadata(self) -> list[dict[str, Any]]:
        with self.session_factory() as db:
            rows = db.execute(
                select(DocumentChunk.source, DocumentChunk.doc_type).where(
                    *self._shared()
                )
            )
            return [{"source": source, "doc_type": kind} for source, kind in rows]

    def count_shared(self) -> int:
        with self.session_factory() as db:
            return (
                db.scalar(
                    select(func.count())
                    .select_from(DocumentChunk)
                    .where(
                        *self._shared(),
                        DocumentChunk.embedding_model == self.embedding_model,
                    )
                )
                or 0
            )

    def clear(self) -> None:
        """Clear only this collection (used to clean up isolated evaluations)."""
        with self.session_factory.begin() as db:
            db.execute(delete(DocumentChunk).where(self._scope()))

    def similarity_search_with_relevance_scores(
        self,
        query: str,
        k: int = 4,
        doc_type: str | None = None,
        user_id: int | None = None,
    ) -> list[tuple[Document, float]]:
        if k <= 0 or (doc_type in USER_SCOPED_TYPES and user_id is None):
            return []
        if user_id is None and doc_type in {
            "career_guide",
            "job_description",
            "learning_resource",
            "interview_prep",
        }:
            vector = list(self._shared_query_embedding(query))
        else:
            vector = self.embeddings.embed_query(query)
        dimensions = _validate_vectors([vector])
        # Materialize matching rows before distance calculation, since pgvector
        # cannot compare vectors with different dimensions.
        stmt = select(DocumentChunk).where(
            self._scope(),
            DocumentChunk.embedding_model == self.embedding_model,
            DocumentChunk.embedding_dimensions == dimensions,
        )
        if doc_type:
            stmt = stmt.where(DocumentChunk.doc_type == doc_type)
        if user_id is not None:
            stmt = stmt.where(DocumentChunk.user_id == user_id)
        else:
            stmt = stmt.where(*self._shared())
        candidates = stmt.cte("candidates").prefix_with("MATERIALIZED")
        distance = candidates.c.embedding.cosine_distance(vector)
        with self.session_factory() as db:
            rows = db.execute(
                select(
                    candidates.c.content,
                    candidates.c.source,
                    candidates.c.doc_type,
                    candidates.c.user_id,
                    distance.label("distance"),
                )
                .order_by(distance, candidates.c.id)
                .limit(k)
            )
            results = []
            for content, source, kind, owner, dist in rows:
                metadata: dict[str, Any] = {"source": source, "doc_type": kind}
                if owner is not None:
                    metadata["user_id"] = owner
                score = max(0.0, min(1.0, 1.0 - float(dist)))
                results.append(
                    (Document(page_content=content, metadata=metadata), score)
                )
            return results


_store: PGVectorStore | None = None


def get_store() -> PGVectorStore:
    global _store
    if _store is None:
        _store = PGVectorStore()
    return _store


def add_document(
    text: str,
    source: str,
    doc_type: str,
    user_id: int | None = None,
    chunk_size: int = 1200,
    chunk_overlap: int = 150,
    stable_ids: bool = False,
) -> int:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    if doc_type in USER_SCOPED_TYPES and user_id is None:
        raise ValueError("Private documents require a user_id")
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )
    chunks = splitter.split_text(text)
    if not chunks:
        return 0
    metadata: dict[str, str | int] = {"source": source, "doc_type": doc_type}
    if user_id is not None:
        metadata["user_id"] = user_id
    docs = [Document(page_content=chunk, metadata=metadata) for chunk in chunks]
    store = get_store()
    ids = [
        str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                repr((store.collection, source, doc_type, user_id, i)),
            )
        )
        if stable_ids
        else str(uuid.uuid4())
        for i in range(len(docs))
    ]
    store.add_documents(docs, ids=ids, replace_source=stable_ids)
    return len(docs)


def delete_user_documents(user_id: int, doc_type: str) -> None:
    get_store().delete_user_documents(user_id, doc_type)


def search(
    query: str, k: int = 4, doc_type: str | None = None, user_id: int | None = None
) -> list[tuple[Document, float]]:
    if doc_type in USER_SCOPED_TYPES and user_id is None:
        logger.warning("Refusing unscoped search over private doc_type=%s", doc_type)
        return []
    try:
        return get_store().similarity_search_with_relevance_scores(
            query, k=k, doc_type=doc_type, user_id=user_id
        )
    except Exception as exc:  # noqa: BLE001 - retrieval is best-effort
        logger.warning("RAG search failed: %s", exc)
        return []

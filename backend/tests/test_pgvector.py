"""Integration tests using PostgreSQL/pgvector and deterministic local vectors."""

import uuid
from unittest.mock import MagicMock

import pytest
from langchain_core.embeddings import Embeddings
from sqlalchemy import delete, select
from sqlalchemy.orm import sessionmaker

from app.auth.models import User
from app.rag import ingest, vector_store
from app.rag.models import DocumentChunk


class AxisEmbeddings(Embeddings):
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        return [1.0, 0.0, 0.0] if "python" in text else [0.0, 1.0, 0.0]


@pytest.fixture()
def store(db_session, monkeypatch):
    store = vector_store.PGVectorStore(
        embeddings=AxisEmbeddings(),
        embedding_model="test-axis",
        session_factory=sessionmaker(bind=db_session.get_bind()),
    )
    monkeypatch.setattr(vector_store, "_store", store)
    return store


def test_cosine_ranking_and_persistence_across_store_instances(store):
    vector_store.add_document("java", "java.txt", "career_guide")
    vector_store.add_document("python", "python.txt", "career_guide")
    fresh = vector_store.PGVectorStore(
        embeddings=AxisEmbeddings(),
        embedding_model=store.embedding_model,
        session_factory=store.session_factory,
    )
    hits = fresh.similarity_search_with_relevance_scores("python", k=2)
    assert [doc.metadata["source"] for doc, _ in hits] == ["python.txt", "java.txt"]
    assert [score for _, score in hits] == pytest.approx([1.0, 0.0])


def test_shared_delete_never_touches_private_docs_with_same_filename(store, test_user):
    vector_store.add_document("python", "same.txt", "career_guide")
    vector_store.add_document("python", "same.txt", "resume", test_user.id)
    vector_store.add_document("python", "same.txt", "user_note", test_user.id)
    assert len(store.shared_metadata()) == 1
    store.delete_shared_documents("same.txt")
    assert store.count_shared() == 0
    mine = vector_store.search("python", k=10, user_id=test_user.id)
    assert {d.metadata["doc_type"] for d, _ in mine} == {"resume", "user_note"}
    assert vector_store.search("python") == []


def test_private_write_requires_owner(store):
    with pytest.raises(ValueError, match="user_id"):
        vector_store.add_document("python", "a.txt", "resume")


def test_stable_ids_are_scoped_and_shorter_reindex_removes_stale_chunks(
    store, test_user, other_user
):
    for owner in (test_user.id, other_user.id):
        vector_store.add_document(
            "python " * 100,
            "same.pdf",
            "resume",
            owner,
            chunk_size=100,
            chunk_overlap=10,
            stable_ids=True,
        )
    vector_store.add_document(
        "python new", "same.pdf", "resume", test_user.id, stable_ids=True
    )
    mine = vector_store.search("python", k=100, doc_type="resume", user_id=test_user.id)
    theirs = vector_store.search(
        "python", k=100, doc_type="resume", user_id=other_user.id
    )
    assert len(mine) == 1 and mine[0][0].page_content == "python new"
    assert len(theirs) > 1
    vector_store.delete_user_documents(test_user.id, "resume")
    assert vector_store.search("python", doc_type="resume", user_id=test_user.id) == []
    assert vector_store.search("python", doc_type="resume", user_id=other_user.id)


def test_different_models_and_dimensions_are_excluded_before_distance(
    store, db_session
):
    vector_store.add_document("python", "valid.txt", "career_guide")
    for model, dims in [("another-model", 3), (store.embedding_model, 2)]:
        db_session.add(
            DocumentChunk(
                id=str(uuid.uuid4()),
                collection=store.collection,
                content="incompatible",
                source="wrong.txt",
                doc_type="career_guide",
                embedding_model=model,
                embedding_dimensions=dims,
                embedding=[1.0] * dims,
            )
        )
    db_session.commit()
    hits = vector_store.search("python", k=10)
    assert [d.metadata["source"] for d, _ in hits] == ["valid.txt"]


def test_seeding_is_not_skipped_when_only_resumes_exist(store, test_user, monkeypatch):
    vector_store.add_document("python", "resume.pdf", "resume", test_user.id)
    monkeypatch.setattr(ingest, "ingest_seed_kb", lambda: {"ingested": 1})
    assert ingest.seed_if_empty() == {"ingested": 1}


def test_user_deletion_cascades_to_chunks(store, test_user, db_session):
    vector_store.add_document("python", "resume.pdf", "resume", test_user.id)
    db_session.execute(delete(User).where(User.id == test_user.id))
    db_session.commit()
    assert db_session.scalar(select(DocumentChunk.id)) is None


def test_evaluation_collections_do_not_modify_application_docs(store, monkeypatch):
    vector_store.add_document("python", "a.txt", "career_guide", stable_ids=True)
    evaluation = vector_store.PGVectorStore(
        collection="evaluation",
        embeddings=AxisEmbeddings(),
        embedding_model=store.embedding_model,
        session_factory=store.session_factory,
    )
    monkeypatch.setattr(vector_store, "_store", evaluation)
    vector_store.add_document("java", "a.txt", "career_guide", stable_ids=True)
    evaluation.clear()
    assert store.count_shared() == 1
    assert evaluation.count_shared() == 0


def test_shared_embedding_cache_preserves_live_deletes_and_bypasses_private_queries(
    store, test_user
):
    vector_store.add_document("python", "a.txt", "career_guide")
    vector_store.add_document("python", "r.txt", "resume", test_user.id)
    embedder = MagicMock(wraps=store.embeddings)
    store._embeddings = embedder
    assert vector_store.search("python", doc_type="career_guide")
    store.delete_shared_documents("a.txt")
    assert vector_store.search("python", doc_type="career_guide") == []
    assert embedder.embed_query.call_count == 1
    for _ in range(2):
        assert vector_store.search("python", doc_type="resume", user_id=test_user.id)
    assert embedder.embed_query.call_count == 3

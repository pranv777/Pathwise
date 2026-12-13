import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy.schema import CreateSchema, DropSchema

from app.auth.db import Base, get_db
from app.auth.dependencies import get_current_user
from app.auth.models import User
from app.auth.security import create_access_token
from app.config import Settings, settings
from app.main import app

TEST_DB_URL = Settings._normalize_db_url(
    os.environ.get("TEST_DATABASE_URL", settings.database_url)
)


def _schema_engine():
    schema = f"pathwise_test_{uuid4().hex}"
    url = make_url(TEST_DB_URL).update_query_dict(
        {"options": f"-csearch_path={schema},public"}
    )
    return schema, create_engine(
        url,
        pool_pre_ping=True,
        execution_options={"schema_translate_map": {None: schema}},
    )


@contextmanager
def _temporary_schema(schema, database_engine):
    with database_engine.begin() as connection:
        connection.execute(CreateSchema(schema))
        connection.execute(
            text("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
        )
    try:
        yield database_engine
    finally:
        with database_engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        database_engine.dispose()


TEST_SCHEMA, engine = _schema_engine()
TestSessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


@pytest.fixture(scope="session", autouse=True)
def create_test_tables():
    with _temporary_schema(TEST_SCHEMA, engine):
        Base.metadata.create_all(bind=engine)
        yield


@pytest.fixture()
def isolated_database():
    schema, database_engine = _schema_engine()
    with _temporary_schema(schema, database_engine):
        yield database_engine


@pytest.fixture()
def db_session():
    db = TestSessionLocal()
    yield db
    db.rollback()
    # Explicitly wipe rows created during the test — a plain rollback()
    # doesn't undo a transaction that was already committed.
    for table in reversed(Base.metadata.sorted_tables):
        db.execute(table.delete())
    db.commit()
    db.close()


@pytest.fixture()
def test_user(db_session):
    import uuid

    unique = uuid.uuid4().hex[:8]
    user = User(
        email=f"test-{unique}@example.com",
        google_id=None,
        name="Test User",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def auth_headers(test_user):
    token = create_access_token(test_user.id, test_user.email)
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def client(db_session, test_user):
    def override_get_db():
        yield db_session

    def override_get_current_user():
        return test_user

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_current_user] = override_get_current_user
    yield TestClient(app)
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def _reset_rate_limits():
    """The suite makes many requests from one 'IP'; don't let slowapi throttle it."""
    from app.rate_limit import limiter

    limiter.reset()
    yield


@pytest.fixture(autouse=True)
def _disable_real_provider_admission(monkeypatch):
    # Scheduler integration tests opt in with their own isolated session factory.
    monkeypatch.setattr(settings, "quota_enabled", False)


@pytest.fixture()
def other_user(db_session):
    import uuid

    unique = uuid.uuid4().hex[:8]
    user = User(
        email=f"other-{unique}@example.com",
        google_id=None,
        name="Other User",
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture()
def as_user(client):
    """Switch the authenticated user mid-test: `as_user(other_user)`."""

    def _switch(user):
        app.dependency_overrides[get_current_user] = lambda: user

    return _switch

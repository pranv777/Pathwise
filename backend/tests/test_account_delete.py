from unittest.mock import patch

import pytest

from app.agents import memory
from app.auth.google import GoogleIdentity
from app.auth.models import SavedJob, User, UserHistory
from app.rag.vector_store import USER_SCOPED_TYPES


@pytest.fixture()
def linked_user(db_session, test_user, monkeypatch):
    test_user.google_id = "google-test-user"
    db_session.commit()
    identity = GoogleIdentity(
        sub=test_user.google_id, email=test_user.email, name=test_user.name
    )
    monkeypatch.setattr(
        "app.api.routes_account.verify_google_credential", lambda *args: identity
    )
    return test_user


def _delete(client):
    return client.request(
        "DELETE", "/api/me", json={"credential": "fresh-google-token"}
    )


def _seed(db, user):
    db.add(UserHistory(user_id=user.id, kind="profile", payload="{}"))
    db.add(SavedJob(user_id=user.id, job_id="j1", title="Intern", company="Acme"))
    db.commit()


def test_wrong_google_account_deletes_nothing(
    client, db_session, linked_user, monkeypatch
):
    _seed(db_session, linked_user)
    wrong = GoogleIdentity(sub="wrong-account", email="wrong@gmail.com", name="Other")
    monkeypatch.setattr(
        "app.api.routes_account.verify_google_credential", lambda *args: wrong
    )
    with patch("app.api.routes_account.delete_user_documents") as delete_docs:
        response = _delete(client)
    assert response.status_code == 401
    delete_docs.assert_not_called()
    assert db_session.query(UserHistory).count() == 1


def test_unlinked_account_requires_google_signin_first(client, test_user, monkeypatch):
    identity = GoogleIdentity(
        sub="google-test-user", email=test_user.email, name="Test"
    )
    monkeypatch.setattr(
        "app.api.routes_account.verify_google_credential", lambda *args: identity
    )
    assert _delete(client).status_code == 401


def test_admins_cannot_delete_themselves(client, db_session, linked_user):
    linked_user.is_admin = True
    db_session.commit()
    assert _delete(client).status_code == 403


def test_delete_account_removes_data_and_session(
    client, db_session, linked_user, other_user
):
    uid = linked_user.id
    _seed(db_session, linked_user)
    _seed(db_session, other_user)
    memory.add_turn(uid, "s1", "hi", "hello")
    with patch("app.api.routes_account.delete_user_documents") as delete_docs:
        response = _delete(client)
    assert response.status_code == 204
    assert "access_token" in response.headers.get("set-cookie", "")
    assert db_session.query(User).filter_by(id=uid).count() == 0
    assert db_session.query(UserHistory).filter_by(user_id=uid).count() == 0
    assert db_session.query(SavedJob).filter_by(user_id=uid).count() == 0
    assert memory.get_messages(uid, "s1") == []
    assert {call.args[1] for call in delete_docs.call_args_list} == USER_SCOPED_TYPES
    assert db_session.get(User, other_user.id) is not None


def test_account_survives_if_vectors_cannot_be_deleted(client, db_session, linked_user):
    _seed(db_session, linked_user)
    with (
        patch(
            "app.api.routes_account.delete_user_documents",
            side_effect=RuntimeError("database down"),
        ),
        pytest.raises(RuntimeError),
    ):
        _delete(client)
    assert db_session.get(User, linked_user.id) is not None
    assert db_session.query(UserHistory).count() == 1

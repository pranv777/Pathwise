from unittest.mock import MagicMock

import pytest
from google.auth.exceptions import GoogleAuthError, TransportError
from sqlalchemy.exc import IntegrityError

from app.api.routes_auth import _google_user
from app.auth.google import GoogleIdentity
from app.auth.models import User
from app.auth.security import decode_access_token
from app.config import settings


@pytest.fixture()
def google(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "test.apps.googleusercontent.com")
    verifier = MagicMock()
    monkeypatch.setattr("app.auth.google.id_token.verify_oauth2_token", verifier)

    def login(**overrides):
        config = client.get("/api/auth/google/config")
        assert config.status_code == 200
        verifier.return_value = {
            "sub": "google-asha",
            "email": "asha@gmail.com",
            "email_verified": True,
            "name": "Asha",
            "picture": "https://example.com/avatar.png",
            "nonce": config.json()["nonce"],
            **overrides,
        }
        return client.post(
            "/api/auth/google", json={"credential": "signed-google-token"}
        )

    return login, verifier


def test_google_creates_account_and_session_cookie(client, google, db_session):
    login, verifier = google
    response = login()
    assert response.status_code == 200
    saved = db_session.query(User).filter_by(google_id="google-asha").one()
    assert response.json()["user"]["id"] == saved.id
    assert response.json()["user"]["picture"] == "https://example.com/avatar.png"
    assert saved.last_login_at is not None
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert decode_access_token(client.cookies.get("access_token"))["sub"] == str(
        saved.id
    )
    assert verifier.call_args.args[0] == "signed-google-token"
    assert verifier.call_args.args[2] == settings.google_client_id
    assert callable(verifier.call_args.args[1])


def test_existing_google_account_reuses_its_id(client, google, db_session):
    login, _ = google
    first = login().json()["user"]["id"]
    response = login(name="Updated Name")
    assert response.json()["user"]["id"] == first
    assert response.json()["user"]["name"] == "Updated Name"
    assert db_session.query(User).filter_by(google_id="google-asha").count() == 1


def test_matching_legacy_account_retains_id_and_admin_access(
    client, google, db_session, test_user
):
    test_user.email = "asha@gmail.com"
    test_user.is_admin = True
    db_session.commit()
    response = google[0]()
    assert response.status_code == 200
    assert response.json()["user"]["id"] == test_user.id
    assert response.json()["user"]["is_admin"] is True


@pytest.mark.parametrize("status", ["suspended", "deactivated"])
def test_inactive_accounts_cannot_sign_in(
    client, google, db_session, test_user, status
):
    test_user.email, test_user.status = "asha@gmail.com", status
    db_session.commit()
    assert google[0]().status_code == 403
    db_session.refresh(test_user)
    assert test_user.google_id is None


@pytest.mark.parametrize(
    "changes",
    [
        {"email_verified": False},
        {"nonce": "wrong"},
        {"nonce": "é"},
        {"nonce": None},
        {"sub": ""},
        {"email": "invalid"},
    ],
)
def test_incomplete_or_unverified_google_identity_is_rejected(client, google, changes):
    assert google[0](**changes).status_code == 401


@pytest.mark.parametrize(
    "error,status",
    [
        (ValueError("bad signature or audience"), 401),
        (GoogleAuthError("wrong issuer"), 401),
        (TransportError("network"), 503),
    ],
)
def test_google_verification_failures_are_handled(client, google, error, status):
    login, verifier = google
    verifier.side_effect = error
    assert login().status_code == status


def test_missing_nonce_is_rejected_before_verification(client, google):
    _, verifier = google
    response = client.post("/api/auth/google", json={"credential": "token"})
    assert response.status_code == 401
    verifier.assert_not_called()


def test_google_client_id_is_required(client, monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    assert client.get("/api/auth/google/config").status_code == 503
    assert (
        client.post("/api/auth/google", json={"credential": "token"}).status_code == 503
    )


def test_nonce_configuration_cannot_be_cached(client, google):
    first = client.get("/api/auth/google/config")
    second = client.get("/api/auth/google/config")
    assert first.json()["nonce"] != second.json()["nonce"]
    assert first.headers["cache-control"] == "no-store"
    assert "HttpOnly" in first.headers["set-cookie"]
    assert "Path=/api" in first.headers["set-cookie"]


def test_external_email_legacy_account_requires_explicit_link(
    client, google, db_session, test_user
):
    test_user.email = "asha@example.com"
    db_session.commit()
    assert google[0](email="asha@example.com").status_code == 409
    assert google[0](email="asha@example.com", hd="example.com").status_code == 200


def test_different_google_identity_cannot_claim_linked_email(
    client, google, db_session, test_user
):
    test_user.email, test_user.google_id = "asha@gmail.com", "another-google-identity"
    db_session.commit()
    assert google[0]().status_code == 409


def test_email_change_cannot_merge_two_accounts(client, google, db_session, other_user):
    login, _ = google
    first = login().json()["user"]["id"]
    response = login(email=other_user.email)
    assert response.status_code == 409
    assert db_session.get(User, first).email == "asha@gmail.com"


def test_new_google_identity_can_use_verified_external_email(client, google):
    assert google[0](email="new@example.com").status_code == 200


def test_concurrent_first_signin_retries_identity_resolution(db_session):
    identity = GoogleIdentity(
        sub="race-id", email="race@gmail.com", name="Race", authoritative_email=True
    )
    db = MagicMock()
    db.query.return_value.filter_by.return_value.first.return_value = None
    db.query.return_value.filter_by.return_value.with_for_update.return_value.first.return_value = None
    db.commit.side_effect = [IntegrityError("insert", {}, Exception()), None]
    user = _google_user(db, identity)
    assert user.google_id == "race-id"
    assert db.commit.call_count == 2
    db.rollback.assert_called_once()


@pytest.mark.parametrize(
    "path",
    [
        "/login",
        "/register",
        "/verify-otp",
        "/resend-otp",
        "/forgot-password",
        "/reset-password",
    ],
)
def test_removed_password_endpoints_are_unavailable(client, path):
    assert client.post("/api/auth" + path, json={}).status_code == 404


def test_logout_clears_session(client):
    response = client.post("/api/auth/logout")
    assert response.status_code == 200
    assert "Max-Age=0" in response.headers["set-cookie"]


def test_google_signin_is_rate_limited(client, google):
    login, _ = google
    statuses = [login().status_code for _ in range(12)]
    assert 429 in statuses

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.auth.dependencies import get_current_user
from app.auth.security import create_access_token


def _request(cookie=None):
    headers = [(b"cookie", f"access_token={cookie}".encode())] if cookie else []
    return Request({"type": "http", "headers": headers})


def test_missing_token_is_401():
    with pytest.raises(HTTPException) as exc:
        get_current_user(_request(), None, MagicMock())
    assert exc.value.status_code == 401


def test_garbage_token_is_401():
    with pytest.raises(HTTPException) as exc:
        get_current_user(_request("garbage"), None, MagicMock())
    assert exc.value.status_code == 401


def test_token_for_a_deleted_user_is_401(db_session):
    token = create_access_token(9999, "gone@example.com")
    with pytest.raises(HTTPException) as exc:
        get_current_user(_request(token), None, db_session)
    assert exc.value.status_code == 401


def test_header_token_is_accepted(db_session, test_user):
    token = create_access_token(test_user.id, test_user.email)
    assert get_current_user(_request(), token, db_session).id == test_user.id


def test_cookie_beats_header_and_inactive_users_are_blocked(db_session, test_user):
    token = create_access_token(test_user.id, test_user.email)
    assert get_current_user(_request(token), "ignored", db_session).id == test_user.id
    test_user.status = "suspended"
    db_session.commit()
    with pytest.raises(HTTPException) as exc:
        get_current_user(_request(token), None, db_session)
    assert exc.value.status_code == 403

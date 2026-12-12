"""Google Identity Services verification shared by sign-in and reauthentication."""

import hmac
import secrets
from functools import partial

from fastapi import HTTPException, Request, Response
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2 import id_token
from pydantic import BaseModel, EmailStr, Field, ValidationError

from app.config import settings


class GoogleIdentity(BaseModel):
    sub: str = Field(min_length=1, max_length=255)
    email: EmailStr
    name: str
    picture: str | None = None
    authoritative_email: bool = False


def issue_google_nonce(response: Response) -> str:
    nonce = secrets.token_urlsafe(32)
    response.set_cookie(
        "google_signin_nonce",
        nonce,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=600,
        path="/api",
    )
    return nonce


def verify_google_credential(credential: str, request: Request) -> GoogleIdentity:
    if not settings.google_client_id:
        raise HTTPException(503, "Google sign-in is not configured on the server.")
    nonce = request.cookies.get("google_signin_nonce")
    if not nonce:
        raise HTTPException(401, "Please reload Google sign-in and try again.")
    try:
        claims = id_token.verify_oauth2_token(
            credential, partial(GoogleRequest(), timeout=10), settings.google_client_id
        )
    except TransportError as exc:
        raise HTTPException(
            503, "Google sign-in is temporarily unavailable. Please try again."
        ) from exc
    except (ValueError, GoogleAuthError) as exc:
        raise HTTPException(
            401, "Google sign-in could not be verified. Please try again."
        ) from exc
    returned_nonce = claims.get("nonce")
    if not isinstance(returned_nonce, str) or not hmac.compare_digest(
        nonce.encode(), returned_nonce.encode()
    ):
        raise HTTPException(
            401, "This Google sign-in attempt expired. Please try again."
        )
    if claims.get("email_verified") is not True:
        raise HTTPException(
            401, "Please verify your email with Google before signing in."
        )
    try:
        email = str(claims.get("email", "")).strip().lower()
        return GoogleIdentity(
            sub=claims.get("sub", ""),
            email=email,
            name=claims.get("name") or email.split("@")[0],
            picture=claims.get("picture"),
            authoritative_email=email.endswith("@gmail.com") or bool(claims.get("hd")),
        )
    except ValidationError as exc:
        raise HTTPException(401, "Google returned incomplete account details.") from exc

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.db import get_db
from app.auth.dependencies import get_current_user
from app.auth.google import GoogleIdentity, issue_google_nonce, verify_google_credential
from app.auth.models import User
from app.auth.security import create_access_token
from app.config import settings
from app.rate_limit import limiter

router = APIRouter(prefix="/api/auth", tags=["auth"])


class GoogleLoginRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=16384)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    picture: str | None = None
    is_admin: bool = False


class LoginResponse(BaseModel):
    user: UserOut


def _google_user(db: Session, identity: GoogleIdentity) -> User:
    # A uniqueness race can occur when the same user opens two sign-in windows.
    for _ in range(2):
        user = db.query(User).filter_by(google_id=identity.sub).first()
        if user is None:
            user = (
                db.query(User).filter_by(email=identity.email).with_for_update().first()
            )
            if user and (user.google_id or not identity.authoritative_email):
                raise HTTPException(
                    409, "This account needs to be linked by an administrator."
                )
        if user and user.status != "active":
            raise HTTPException(
                403, "This account is not active. Contact your placement cell."
            )
        if user is None:
            user = User(
                email=identity.email, name=identity.name, google_id=identity.sub
            )
            db.add(user)
        user.google_id = identity.sub
        user.email = identity.email
        user.name = identity.name
        user.picture = identity.picture
        user.last_login_at = datetime.now(UTC)
        try:
            db.commit()
            db.refresh(user)
            return user
        except IntegrityError:
            db.rollback()
    raise HTTPException(409, "This Google account conflicts with an existing account.")


@router.get("/google/config")
def google_config(response: Response):
    if not settings.google_client_id:
        raise HTTPException(503, "Google sign-in is not configured on the server.")
    response.headers["Cache-Control"] = "no-store"
    return {
        "client_id": settings.google_client_id,
        "nonce": issue_google_nonce(response),
    }


@router.post("/google", response_model=LoginResponse)
@limiter.limit("10/minute")
def google_login(
    request: Request,
    body: GoogleLoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    identity = verify_google_credential(body.credential, request)
    user = _google_user(db, identity)
    response.set_cookie(
        "access_token",
        create_access_token(user.id, user.email),
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=settings.jwt_expire_minutes * 60,
        path="/",
    )
    response.delete_cookie("google_signin_nonce", path="/api")
    response.headers["Cache-Control"] = "no-store"
    return LoginResponse(user=UserOut.model_validate(user))


@router.get("/me", response_model=UserOut)
async def me(current_user: User = Depends(get_current_user)):
    return UserOut.model_validate(current_user)


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("google_signin_nonce", path="/api")
    return {"status": "logged out"}

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.agents.analysis_checkpoint import delete_analysis_runs
from app.agents.memory import clear_user
from app.auth.db import get_db
from app.auth.dependencies import get_current_user
from app.auth.google import verify_google_credential
from app.auth.models import SavedJob, User, UserHistory
from app.rag.vector_store import USER_SCOPED_TYPES, delete_user_documents

router = APIRouter(prefix="/api/me", tags=["account"])


@router.delete("/data", status_code=204)
async def delete_my_data(
    current_user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> Response:
    """Delete the caller's resume vectors, saved profile, history and chat memory.

    The account itself is kept.
    """
    # Vectors first: if this fails nothing else is deleted and the user can retry.
    for doc_type in sorted(USER_SCOPED_TYPES):
        await asyncio.to_thread(delete_user_documents, current_user.id, doc_type)

    delete_analysis_runs(db, current_user.id)
    db.query(SavedJob).filter(SavedJob.user_id == current_user.id).delete(
        synchronize_session=False
    )
    db.query(UserHistory).filter(UserHistory.user_id == current_user.id).delete(
        synchronize_session=False
    )
    db.commit()
    clear_user(current_user.id)
    return Response(status_code=204)


class DeleteAccountRequest(BaseModel):
    credential: str = Field(min_length=1, max_length=16384)


@router.delete("", status_code=204)
async def delete_my_account(
    body: DeleteAccountRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Permanently delete the caller's account and everything attached to it."""
    if current_user.is_admin:
        # Prevents locking yourself out. Demote the admin in the database first.
        raise HTTPException(403, "Admin accounts can't be deleted here.")
    identity = verify_google_credential(body.credential, request)
    if not current_user.google_id or identity.sub != current_user.google_id:
        raise HTTPException(
            401, "Sign in with the Google account associated with this profile."
        )

    user_id = current_user.id

    # Vectors first: if this fails nothing else is deleted and the user can retry.
    for doc_type in sorted(USER_SCOPED_TYPES):
        await asyncio.to_thread(delete_user_documents, user_id, doc_type)

    delete_analysis_runs(db, user_id)
    db.query(SavedJob).filter(SavedJob.user_id == user_id).delete(
        synchronize_session=False
    )
    db.query(UserHistory).filter(UserHistory.user_id == user_id).delete(
        synchronize_session=False
    )
    db.delete(current_user)
    db.commit()
    clear_user(user_id)

    response = Response(status_code=204)
    response.delete_cookie("access_token", path="/")
    response.delete_cookie("google_signin_nonce", path="/api")
    return response

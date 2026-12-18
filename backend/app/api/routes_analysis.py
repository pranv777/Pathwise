"""User-owned LangGraph runs with durable checkpoints and retry-safe advancement."""

import json
import logging
import math
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from groq import APIConnectionError, APIStatusError
from sqlalchemy import or_, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.agents.analysis_checkpoint import (
    LEASE_SECONDS,
    AnalysisSaver,
    WorkflowLeaseLost,
)
from app.agents.analysis_workflow import RESULT_KEYS, STEPS, build_analysis_graph
from app.auth.db import get_db
from app.auth.dependencies import get_current_user
from app.auth.models import AnalysisRun, User
from app.config import settings
from app.llm_quota import QuotaDeferred
from app.models.schemas import (
    AnalysisResumeRequest,
    AnalysisRunRequest,
    AnalysisRunResponse,
)
from app.rate_limit import limiter
from app.utils.structured import _retry_after

router = APIRouter(prefix="/api/analysis-runs", tags=["analysis workflow"])
logger = logging.getLogger(__name__)


def _owned_run(db: Session, run_id: str, user_id: int) -> AnalysisRun:
    row = db.query(AnalysisRun).filter_by(id=run_id, user_id=user_id).first()
    if row is None:
        raise HTTPException(404, "Preparation plan not found.")
    return row


def _graph(db: Session, row: AnalysisRun, token: str | None = None):
    return build_analysis_graph(
        AnalysisSaver(sessionmaker(bind=db.get_bind()), row.id, token),
        combined=json.loads(row.inputs).get("combined_analysis", False),
    )


def _describe(db: Session, row: AnalysisRun) -> AnalysisRunResponse:
    snapshot = _graph(db, row).get_state({"configurable": {"thread_id": row.id}})
    checkpoint_id = snapshot.config.get("configurable", {}).get("checkpoint_id")
    next_step = (
        snapshot.next[0] if snapshot.next else (None if checkpoint_id else STEPS[0])
    )
    status = row.status
    if next_step is None:
        status = "completed"
    elif status == "running" and (
        row.lease_until is None
        or row.lease_until.replace(tzinfo=UTC) <= datetime.now(UTC)
    ):
        status = "ready"
    state = snapshot.values
    now = datetime.now(UTC)
    expired = bool(row.deadline_at and row.deadline_at <= now and status != "completed")
    if expired and status != "running":
        status = "failed"
    if expired or row.error == "WorkflowDeadlineExceeded":
        message = "This attempt's time window ended. Your progress is saved; resume again when the service is available."
    elif status == "waiting":
        message = "The AI service is busy. Your saved plan will continue automatically."
    elif status == "failed":
        message = (
            "The AI service is at its usage limit. Retry later; completed steps are saved."
            if row.error == "RateLimitError"
            else "A preparation step failed. Resume to retry it."
        )
    else:
        message = ""
    return AnalysisRunResponse(
        id=row.id,
        status=status,
        next_step=next_step,
        completed_steps=[step for step, key in zip(STEPS, RESULT_KEYS) if key in state],
        checkpoint_id=checkpoint_id,
        error=message,
        retry_after_seconds=max(1, math.ceil((row.retry_at - now).total_seconds()))
        if status == "waiting" and row.retry_at
        else None,
        deadline_at=row.deadline_at,
        job=json.loads(row.inputs)["job"],
        **{key: state[key] for key in RESULT_KEYS if key in state},
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.post("", response_model=AnalysisRunResponse, status_code=201)
@limiter.limit("15/minute")
def create_run(
    request: Request,
    body: AnalysisRunRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    run_id = str(body.run_id)
    inputs = {"profile": body.profile.model_dump(), "job": body.job.model_dump()}
    row = db.get(AnalysisRun, run_id)
    if row is None:
        row = AnalysisRun(
            id=run_id,
            user_id=current_user.id,
            inputs=json.dumps({**inputs, "combined_analysis": True}),
            deadline_at=datetime.now(UTC)
            + timedelta(seconds=settings.analysis_deadline_seconds),
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            row = _owned_run(db, run_id, current_user.id)
    stored_inputs = json.loads(row.inputs)
    if row.user_id != current_user.id or any(
        stored_inputs.get(key) != value for key, value in inputs.items()
    ):
        raise HTTPException(
            409, "This request identifier already belongs to another preparation plan."
        )
    return _describe(db, row)


@router.get("", response_model=list[AnalysisRunResponse])
def list_runs(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(AnalysisRun)
        .filter_by(user_id=current_user.id)
        .order_by(AnalysisRun.updated_at.desc())
        .limit(20)
        .all()
    )
    return [_describe(db, row) for row in rows]


@router.get("/{run_id}", response_model=AnalysisRunResponse)
def get_run(
    run_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return _describe(db, _owned_run(db, str(run_id), current_user.id))


@router.post("/{run_id}/resume", response_model=AnalysisRunResponse)
@limiter.limit("30/minute")
def resume_run(
    request: Request,
    run_id: UUID,
    body: AnalysisResumeRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    run_id_str = str(run_id)
    row = _owned_run(db, run_id_str, current_user.id)
    now = datetime.now(UTC)
    saved = _describe(db, row)
    if saved.status == "completed" or saved.checkpoint_id != body.checkpoint_id:
        return saved
    if body.restart_deadline and saved.status == "failed":
        row.deadline_at = now + timedelta(seconds=settings.analysis_deadline_seconds)
        row.automatic_retries = 0
        row.retry_at = None
        row.error = ""
        row.status = "ready"
        db.commit()
        saved = _describe(db, row)
    if row.deadline_at is None:
        row.deadline_at = now + timedelta(seconds=settings.analysis_deadline_seconds)
        db.commit()
    if row.deadline_at <= now:
        row.status, row.error = "failed", "WorkflowDeadlineExceeded"
        db.commit()
        return _describe(db, row)
    if saved.status == "waiting" and row.retry_at and row.retry_at > now:
        return _describe(db, row)
    now, token = datetime.now(UTC), str(uuid4())
    acquired = db.execute(
        update(AnalysisRun)
        .execution_options(synchronize_session=False)
        .where(
            AnalysisRun.id == run_id_str,
            AnalysisRun.user_id == current_user.id,
            or_(AnalysisRun.retry_at.is_(None), AnalysisRun.retry_at <= now),
            or_(AnalysisRun.lease_until.is_(None), AnalysisRun.lease_until <= now),
        )
        .values(
            status="running",
            error="",
            lease_token=token,
            lease_until=now + timedelta(seconds=LEASE_SECONDS),
            updated_at=now,
        )
    )
    db.commit()
    if acquired.rowcount != 1:
        db.expire_all()
        latest = _describe(db, _owned_run(db, run_id_str, current_user.id))
        if latest.status == "waiting":
            return latest
        raise HTTPException(
            409,
            "This preparation step is already running. Check saved progress shortly.",
        )
    status, error = "ready", ""
    retry_at = None
    automatic_retries = row.automatic_retries
    deadline_at = row.deadline_at
    try:
        db.expire_all()
        row = _owned_run(db, run_id_str, current_user.id)
        saved = _describe(db, row)
        # A request whose response was lost must not accidentally advance twice.
        if saved.checkpoint_id == body.checkpoint_id:
            graph = _graph(db, row, token)
            graph.invoke(
                json.loads(row.inputs) if saved.checkpoint_id is None else None,
                {"configurable": {"thread_id": run_id_str}},
            )
            status = (
                "completed"
                if not graph.get_state({"configurable": {"thread_id": run_id_str}}).next
                else "ready"
            )
    except WorkflowLeaseLost as exc:
        raise HTTPException(
            409, "This run changed while the step was executing. Reload saved progress."
        ) from exc
    except QuotaDeferred as exc:
        retry_at = datetime.now(UTC) + timedelta(seconds=exc.retry_after_seconds)
        status, error = "waiting", "QuotaDeferred"
    except (APIStatusError, APIConnectionError) as exc:
        transient = isinstance(exc, APIConnectionError) or (
            isinstance(exc, APIStatusError)
            and (exc.status_code == 429 or exc.status_code >= 500)
        )
        automatic_retries += 1
        if transient and automatic_retries <= settings.analysis_max_automatic_retries:
            delay = _retry_after(exc) or min(5 * 2 ** (automatic_retries - 1), 30)
            retry_at = datetime.now(UTC) + timedelta(seconds=delay)
            status, error = "waiting", type(exc).__name__
        else:
            status, error = "failed", type(exc).__name__
    except Exception as exc:
        logger.warning(
            "Preparation step failed for run %s (%s)", run_id_str, type(exc).__name__
        )
        status, error = "failed", type(exc).__name__
    finally:
        db.rollback()
        if retry_at and deadline_at and retry_at >= deadline_at:
            status, error = "failed", "WorkflowDeadlineExceeded"
        db.execute(
            update(AnalysisRun)
            .execution_options(synchronize_session=False)
            .where(
                AnalysisRun.id == run_id_str,
                AnalysisRun.lease_token == token,
            )
            .values(
                status=status,
                error=error,
                lease_token=None,
                lease_until=None,
                retry_at=retry_at,
                automatic_retries=automatic_retries,
                updated_at=datetime.now(UTC),
            )
        )
        db.commit()
    db.expire_all()
    return _describe(db, _owned_run(db, run_id_str, current_user.id))

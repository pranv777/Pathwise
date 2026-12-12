"""LangGraph persistence in the application's PostgreSQL database."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from datetime import UTC, datetime, timedelta
from threading import RLock
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import (
    WRITES_IDX_MAP,
    BaseCheckpointSaver,
    ChannelVersions,
    Checkpoint,
    CheckpointMetadata,
    CheckpointTuple,
    get_checkpoint_metadata,
)
from sqlalchemy import update
from sqlalchemy.orm import Session, sessionmaker

from app.auth.models import AnalysisCheckpoint, AnalysisRun, AnalysisWrite

LEASE_SECONDS = 300


class WorkflowLeaseLost(RuntimeError):
    pass


class AnalysisSaver(BaseCheckpointSaver):
    """One graph thread per run, fenced by the request's database lease.

    Each operation owns its session because LangGraph writes checkpoints on
    background threads. The lock serializes this saver's checkpoint writes.
    """

    def __init__(
        self, sessions: sessionmaker[Session], run_id: str, token: str | None = None
    ):
        super().__init__()
        self.sessions = sessions
        self.run_id = run_id
        self.token = token
        self.lock = RLock()

    def _config(self, checkpoint_id: str) -> RunnableConfig:
        return {
            "configurable": {
                "thread_id": self.run_id,
                "checkpoint_ns": "",
                "checkpoint_id": checkpoint_id,
            }
        }

    def _check_writer(self, db: Session) -> None:
        if self.token is None:
            raise WorkflowLeaseLost("This checkpoint reader has no write lease")
        result = db.execute(
            update(AnalysisRun)
            .execution_options(synchronize_session=False)
            .where(AnalysisRun.id == self.run_id, AnalysisRun.lease_token == self.token)
            .values(lease_until=datetime.now(UTC) + timedelta(seconds=LEASE_SECONDS))
        )
        if result.rowcount != 1:
            raise WorkflowLeaseLost("The run was deleted or resumed by another request")

    def get_tuple(self, config: RunnableConfig) -> CheckpointTuple | None:
        with self.lock, self.sessions() as db:
            query = db.query(AnalysisCheckpoint).filter_by(run_id=self.run_id)
            checkpoint_id = config["configurable"].get("checkpoint_id")
            if checkpoint_id:
                query = query.filter_by(checkpoint_id=checkpoint_id)
            row = query.order_by(AnalysisCheckpoint.checkpoint_id.desc()).first()
            if row is None:
                return None
            writes = (
                db.query(AnalysisWrite)
                .filter_by(
                    run_id=self.run_id,
                    checkpoint_id=row.checkpoint_id,
                )
                .order_by(AnalysisWrite.task_id, AnalysisWrite.position)
                .all()
            )
            return CheckpointTuple(
                config=self._config(row.checkpoint_id),
                checkpoint=self.serde.loads_typed((row.value_type, row.value)),
                metadata=self.serde.loads_typed(
                    (row.metadata_type, row.metadata_value)
                ),
                parent_config=self._config(row.parent_id) if row.parent_id else None,
                pending_writes=[
                    (
                        w.task_id,
                        w.channel,
                        self.serde.loads_typed((w.value_type, w.value)),
                    )
                    for w in writes
                ],
            )

    def list(
        self,
        config: RunnableConfig | None,
        *,
        filter: dict[str, Any] | None = None,
        before: RunnableConfig | None = None,
        limit: int | None = None,
    ) -> Iterator[CheckpointTuple]:
        with self.lock, self.sessions() as db:
            query = db.query(AnalysisCheckpoint.checkpoint_id).filter_by(
                run_id=self.run_id
            )
            if before:
                query = query.filter(
                    AnalysisCheckpoint.checkpoint_id
                    < before["configurable"]["checkpoint_id"]
                )
            ids = query.order_by(AnalysisCheckpoint.checkpoint_id.desc()).all()
        count = 0
        for (checkpoint_id,) in ids:
            if limit is not None and count >= limit:
                return
            saved = self.get_tuple(self._config(checkpoint_id))
            if saved and (
                not filter or all(saved.metadata.get(k) == v for k, v in filter.items())
            ):
                count += 1
                yield saved

    def put(
        self,
        config: RunnableConfig,
        checkpoint: Checkpoint,
        metadata: CheckpointMetadata,
        new_versions: ChannelVersions,
    ) -> RunnableConfig:
        value_type, value = self.serde.dumps_typed(checkpoint)
        metadata_type, metadata_value = self.serde.dumps_typed(
            get_checkpoint_metadata(config, metadata)
        )
        with self.lock, self.sessions.begin() as db:
            self._check_writer(db)
            db.merge(
                AnalysisCheckpoint(
                    run_id=self.run_id,
                    checkpoint_id=checkpoint["id"],
                    parent_id=config["configurable"].get("checkpoint_id"),
                    value_type=value_type,
                    value=value,
                    metadata_type=metadata_type,
                    metadata_value=metadata_value,
                )
            )
        return self._config(checkpoint["id"])

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        checkpoint_id = config["configurable"]["checkpoint_id"]
        with self.lock, self.sessions.begin() as db:
            self._check_writer(db)
            for index, (channel, value) in enumerate(writes):
                position = WRITES_IDX_MAP.get(channel, index)
                key = (self.run_id, checkpoint_id, task_id, position)
                existing = db.get(AnalysisWrite, key)
                if existing and position >= 0:
                    continue
                # Store the exception class, never exception input or credentials.
                if isinstance(value, BaseException):
                    value = type(value).__name__
                value_type, encoded = self.serde.dumps_typed(value)
                db.merge(
                    AnalysisWrite(
                        run_id=self.run_id,
                        checkpoint_id=checkpoint_id,
                        task_id=task_id,
                        position=position,
                        channel=channel,
                        value_type=value_type,
                        value=encoded,
                    )
                )


def delete_analysis_runs(db: Session, user_id: int) -> None:
    """Remove checkpoints in the same transaction as user data deletion."""
    # Match the writer's lock order before deleting dependent checkpoint rows.
    db.query(AnalysisRun).filter_by(user_id=user_id).with_for_update().all()
    ids = db.query(AnalysisRun.id).filter_by(user_id=user_id)
    db.query(AnalysisWrite).filter(AnalysisWrite.run_id.in_(ids)).delete(
        synchronize_session=False
    )
    db.query(AnalysisCheckpoint).filter(AnalysisCheckpoint.run_id.in_(ids)).delete(
        synchronize_session=False
    )
    db.query(AnalysisRun).filter_by(user_id=user_id).delete(synchronize_session=False)

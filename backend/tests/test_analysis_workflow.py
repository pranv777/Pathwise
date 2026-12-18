import json
from datetime import UTC, datetime, timedelta
from itertools import pairwise
from threading import Barrier
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from groq import RateLimitError
from langgraph.graph import END, START, StateGraph

from app.agents import analysis_workflow as workflow
from app.agents.analysis_checkpoint import (
    AnalysisSaver,
    WorkflowLeaseLost,
    delete_analysis_runs,
)
from app.auth.models import AnalysisCheckpoint, AnalysisRun, AnalysisWrite
from app.models.schemas import (
    InterviewGenerateResponse,
    InterviewQuestion,
    JobMatchResponse,
    LearningResource,
    LearningRoadmapResponse,
    SkillGapResponse,
)


@pytest.fixture()
def agents(monkeypatch):
    results = {
        "run_job_analysis": (
            JobMatchResponse(
                match_score=80,
                matched_skills=["Python"],
                missing_skills=["Docker"],
                rationale="Good fit",
            ),
            SkillGapResponse(
                missing_skills=["Docker"],
                priority_order=["Docker"],
                explanation="Learn Docker",
            ),
        ),
        "run_learning_agent": LearningRoadmapResponse(
            roadmap=[
                LearningResource(
                    skill="Docker", resources=["Docker docs"], estimated_weeks=2
                )
            ],
            total_estimated_weeks=2,
        ),
        "run_interview_generate": InterviewGenerateResponse(
            questions=[
                InterviewQuestion(
                    question="What is a container?",
                    category="technical",
                    answer="An isolated process",
                ),
            ]
        ),
    }
    mocks = {}
    for name, result in results.items():
        mocks[name] = MagicMock(return_value=result)
        monkeypatch.setattr(workflow, name, mocks[name])
    return mocks


def create(client, **changes):
    body = {
        "run_id": str(uuid4()),
        "profile": {"name": "Asha", "skills": ["Python"]},
        "job": {
            "id": "job-1",
            "title": "Backend Intern",
            "company": "Acme",
            "description": "Python and Docker",
        },
        **changes,
    }
    response = client.post("/api/analysis-runs", json=body)
    assert response.status_code == 201, response.text
    return response.json()


def advance(client, run):
    response = client.post(
        f"/api/analysis-runs/{run['id']}/resume",
        json={"checkpoint_id": run["checkpoint_id"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_workflow_checkpoints_each_step_and_completes(client, agents):
    run = create(client)
    assert run["status"] == "ready"
    assert not run["completed_steps"]
    for completed_count in (2, 3, 4):
        run = advance(client, run)
        assert run["completed_steps"] == list(workflow.STEPS[:completed_count])
        assert run["checkpoint_id"]
    assert run["status"] == "completed"
    assert run["next_step"] is None
    assert run["roadmap"]["total_estimated_weeks"] == 2
    assert len(run["interview_questions"]) == 1
    for mock in agents.values():
        mock.assert_called_once()
    advance(client, run)
    for mock in agents.values():
        mock.assert_called_once()


def test_match_only_checkpoint_from_previous_graph_resumes(
    client, agents, db_session, monkeypatch
):
    from app.api import routes_analysis

    match, gap = agents["run_job_analysis"].return_value

    def previous_graph(saver, **kwargs):
        builder = StateGraph(workflow.AnalysisState)
        builder.add_node("job_analysis", lambda state: {"match": match.model_dump()})
        builder.add_node("skill_gaps", workflow.identify_gaps)
        builder.add_node("learning", workflow.build_roadmap)
        builder.add_node("interview", workflow.prepare_interview)
        for previous, following in pairwise((START, *workflow.STEPS, END)):
            builder.add_edge(previous, following)
        return builder.compile(
            checkpointer=saver, interrupt_after=list(workflow.STEPS[:-1])
        )

    run = create(client)
    row = db_session.get(AnalysisRun, run["id"])
    inputs = json.loads(row.inputs)
    del inputs["combined_analysis"]
    row.inputs = json.dumps(inputs)
    db_session.commit()
    with monkeypatch.context() as legacy:
        legacy.setattr(routes_analysis, "build_analysis_graph", previous_graph)
        saved = advance(client, run)
    assert saved["completed_steps"] == ["job_analysis"]
    old_gap_agent = MagicMock(return_value=gap)
    monkeypatch.setattr(workflow, "run_skill_gap_agent", old_gap_agent)
    resumed = advance(client, saved)
    assert resumed["match"] == saved["match"]
    assert resumed["skill_gap"] == gap.model_dump()
    assert advance(client, advance(client, resumed))["status"] == "completed"
    old_gap_agent.assert_called_once()
    agents["run_job_analysis"].assert_not_called()


def test_parallel_followups_reuse_successful_result_after_deferral(
    client, agents, db_session, monkeypatch
):
    from app.config import settings
    from app.llm_quota import QuotaDeferred

    monkeypatch.setattr(settings, "analysis_parallel_followups", True)
    saved = advance(client, create(client))
    # The choice is checkpointed, so a config change cannot reroute a saved run.
    monkeypatch.setattr(settings, "analysis_parallel_followups", False)
    both_started = Barrier(2, timeout=5)
    learning = agents["run_learning_agent"]
    interview = agents["run_interview_generate"]

    def defer_learning(*args, **kwargs):
        both_started.wait()
        raise QuotaDeferred(10)

    def finish_interview(*args, **kwargs):
        both_started.wait()
        return interview.return_value

    learning.side_effect = defer_learning
    interview.side_effect = finish_interview
    waiting = advance(client, saved)
    assert waiting["status"] == "waiting"
    assert waiting["next_step"] == "learning"
    row = db_session.get(AnalysisRun, saved["id"])
    row.retry_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()

    learning.side_effect = None
    completed = advance(client, waiting)
    assert completed["status"] == "completed"
    assert completed["completed_steps"] == list(workflow.STEPS)
    assert learning.call_count == 2
    interview.assert_called_once()
    agents["run_job_analysis"].assert_called_once()


@pytest.mark.parametrize("failed_step", [1, 2])
def test_failed_step_resumes_using_saved_outputs(client, agents, failed_step):
    names = list(agents)
    run = create(client)
    for _ in range(failed_step):
        run = advance(client, run)
    saved_checkpoint = run["checkpoint_id"]
    agents[names[failed_step]].side_effect = RuntimeError("private upstream data")
    failed = advance(client, run)
    assert failed["status"] == "failed"
    assert failed["checkpoint_id"] == saved_checkpoint
    assert "private upstream data" not in str(failed)
    # Every API call builds a new graph and saver, recovering only database state.
    reloaded = client.get(f"/api/analysis-runs/{run['id']}").json()
    agents[names[failed_step]].side_effect = None
    resumed = advance(client, reloaded)
    for _ in range(2 - failed_step):
        resumed = advance(client, resumed)
    assert resumed["status"] == "completed"
    for index, name in enumerate(names):
        assert agents[name].call_count == (2 if index == failed_step else 1)


def test_initial_failure_can_resume(client, agents):
    run = create(client)
    agents["run_job_analysis"].side_effect = RuntimeError("offline")
    failed = advance(client, run)
    assert failed["status"] == "failed"
    agents["run_job_analysis"].side_effect = None
    resumed = advance(client, failed)
    assert resumed["completed_steps"] == ["job_analysis", "skill_gaps"]


def test_quota_failure_preserves_checkpoint_and_explains_retry(
    client, agents, db_session
):
    first = advance(client, create(client))
    agents["run_learning_agent"].side_effect = RateLimitError(
        "private account information",
        response=httpx.Response(
            429, request=httpx.Request("POST", "https://provider.example")
        ),
        body={},
    )
    failed = advance(client, first)
    assert failed["status"] == "waiting"
    assert failed["checkpoint_id"] == first["checkpoint_id"]
    assert failed["completed_steps"] == ["job_analysis", "skill_gaps"]
    assert "saved" in failed["error"]
    assert failed["retry_after_seconds"] >= 1
    assert "private account information" not in str(failed)
    agents["run_learning_agent"].side_effect = None
    assert advance(client, failed)["status"] == "waiting"
    assert agents["run_learning_agent"].call_count == 1
    row = db_session.get(AnalysisRun, first["id"])
    row.retry_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    resumed = advance(client, failed)
    assert resumed["completed_steps"] == ["job_analysis", "skill_gaps", "learning"]
    assert agents["run_job_analysis"].call_count == 1


def test_repeated_request_does_not_advance_twice(client, agents):
    initial = create(client)
    first = advance(client, initial)
    repeated = advance(client, initial)
    assert repeated["checkpoint_id"] == first["checkpoint_id"]
    agents["run_job_analysis"].assert_called_once()
    agents["run_learning_agent"].assert_not_called()


def test_admission_wait_does_not_repeat_completed_stages(client, agents, db_session):
    from app.llm_quota import QuotaDeferred

    run = advance(client, create(client))
    agents["run_learning_agent"].side_effect = QuotaDeferred(10)
    waiting = advance(client, run)
    assert waiting["status"] == "waiting"
    assert waiting["checkpoint_id"] == run["checkpoint_id"]
    assert advance(client, waiting)["status"] == "waiting"
    assert agents["run_learning_agent"].call_count == 1
    row = db_session.get(AnalysisRun, run["id"])
    assert row.automatic_retries == 0
    row.retry_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    agents["run_learning_agent"].side_effect = None
    assert advance(client, waiting)["completed_steps"] == [
        "job_analysis",
        "skill_gaps",
        "learning",
    ]
    agents["run_job_analysis"].assert_called_once()


def test_deadline_requires_explicit_restart(client, agents, db_session):
    run = advance(client, create(client))
    row = db_session.get(AnalysisRun, run["id"])
    row.deadline_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    expired = advance(client, run)
    assert expired["status"] == "failed"
    assert "time window ended" in expired["error"]
    agents["run_learning_agent"].assert_not_called()
    resumed = client.post(
        f"/api/analysis-runs/{run['id']}/resume",
        json={
            "checkpoint_id": expired["checkpoint_id"],
            "restart_deadline": True,
        },
    ).json()
    assert resumed["completed_steps"] == ["job_analysis", "skill_gaps", "learning"]
    agents["run_job_analysis"].assert_called_once()


def test_wait_beyond_deadline_stops_without_retry(client, agents):
    from app.llm_quota import QuotaDeferred

    agents["run_job_analysis"].side_effect = QuotaDeferred(3600)
    failed = advance(client, create(client))
    assert failed["status"] == "failed"
    assert "time window ended" in failed["error"]


def test_transient_retry_budget_is_bounded(client, agents, db_session, monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "analysis_max_automatic_retries", 1)
    agents["run_job_analysis"].side_effect = RateLimitError(
        "busy",
        response=httpx.Response(
            429, request=httpx.Request("POST", "https://provider.example")
        ),
        body={},
    )
    waiting = advance(client, create(client))
    assert waiting["status"] == "waiting"
    row = db_session.get(AnalysisRun, waiting["id"])
    row.retry_at = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    assert advance(client, waiting)["status"] == "failed"


def test_users_cannot_read_or_resume_other_runs(client, agents, other_user, as_user):
    run = create(client)
    as_user(other_user)
    assert client.get(f"/api/analysis-runs/{run['id']}").status_code == 404
    assert (
        client.post(f"/api/analysis-runs/{run['id']}/resume", json={}).status_code
        == 404
    )
    assert client.get("/api/analysis-runs").json() == []


def test_create_request_is_idempotent_and_inputs_are_immutable(client, agents):
    run_id = str(uuid4())
    first = create(client, run_id=run_id)
    second = create(client, run_id=run_id)
    assert first["id"] == second["id"]
    assert len(client.get("/api/analysis-runs").json()) == 1
    response = client.post(
        "/api/analysis-runs",
        json={
            "run_id": run_id,
            "profile": {"skills": ["Java"]},
            "job": first["job"],
        },
    )
    assert response.status_code == 409


def test_active_lease_rejects_duplicate_execution_and_expired_lease_recovers(
    client, agents, db_session
):
    run = create(client)
    row = db_session.get(AnalysisRun, run["id"])
    row.status, row.lease_token = "running", "old-worker"
    row.lease_until = datetime.now(UTC) + timedelta(minutes=5)
    db_session.commit()
    assert (
        client.post(f"/api/analysis-runs/{run['id']}/resume", json={}).status_code
        == 409
    )
    row.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    db_session.commit()
    assert advance(client, run)["completed_steps"] == ["job_analysis", "skill_gaps"]


def test_stale_writer_is_fenced_and_data_deletion_removes_checkpoints(
    client, agents, db_session
):
    run = advance(client, create(client))
    assert db_session.query(AnalysisCheckpoint).count() > 0
    from sqlalchemy.orm import sessionmaker

    saver = AnalysisSaver(
        sessionmaker(bind=db_session.get_bind()), run["id"], "stale-worker"
    )
    with pytest.raises(WorkflowLeaseLost):
        saver.put_writes(
            {"configurable": {"checkpoint_id": run["checkpoint_id"]}},
            [("test", 1)],
            "task",
        )
    row = db_session.get(AnalysisRun, run["id"])
    delete_analysis_runs(db_session, row.user_id)
    db_session.commit()
    assert db_session.query(AnalysisWrite).count() == 0
    assert db_session.query(AnalysisCheckpoint).count() == 0
    assert db_session.query(AnalysisRun).count() == 0


def test_checkpoint_survives_reopening_the_database(
    client, agents, test_user, isolated_database
):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.auth.db import Base, get_db
    from app.auth.models import User
    from app.main import app

    engine = isolated_database
    url = engine.url
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine)
    with sessions.begin() as db:
        db.add(User(id=test_user.id, email="saved@example.com", name="Saved user"))

    def database():
        with sessions() as db:
            yield db

    original = app.dependency_overrides[get_db]
    app.dependency_overrides[get_db] = database
    try:
        run = advance(client, create(client))
        engine.dispose()
        engine = create_engine(url)
        sessions.configure(bind=engine)
        restored = client.get(f"/api/analysis-runs/{run['id']}").json()
        assert restored["match"]["match_score"] == 80
        assert advance(client, restored)["completed_steps"] == [
            "job_analysis",
            "skill_gaps",
            "learning",
        ]
        agents["run_job_analysis"].assert_called_once()
    finally:
        app.dependency_overrides[get_db] = original
        engine.dispose()


def test_delete_my_data_removes_workflow_inputs_and_checkpoints(
    client, agents, db_session, monkeypatch
):
    monkeypatch.setattr(
        "app.api.routes_account.delete_user_documents", lambda *args: None
    )
    advance(client, create(client))
    assert client.delete("/api/me/data").status_code == 204
    assert db_session.query(AnalysisRun).count() == 0
    assert db_session.query(AnalysisCheckpoint).count() == 0
    assert db_session.query(AnalysisWrite).count() == 0


def test_migration_preserves_existing_users_and_can_downgrade(
    isolated_database, monkeypatch
):
    from alembic.config import Config
    from sqlalchemy import MetaData, Table, inspect
    from sqlalchemy.orm import Session

    from alembic import command
    from app.auth.models import User
    from app.config import settings

    engine = isolated_database
    url = engine.url.render_as_string(hide_password=False)
    schema = engine.get_execution_options()["schema_translate_map"][None]
    monkeypatch.setattr(settings, "database_url", url)
    # Alembic's CLI logging setup must not disable pytest's existing loggers.
    monkeypatch.setattr("logging.config.fileConfig", lambda *args, **kwargs: None)
    config = Config("alembic.ini")
    command.upgrade(config, "a1b2c3d4e5f6")
    try:
        with engine.begin() as connection:
            legacy_users = Table("users", MetaData(), autoload_with=connection)
            connection.execute(
                legacy_users.insert().values(
                    email="existing@example.com",
                    name="Existing user",
                    created_at=datetime.now(UTC),
                )
            )
        command.upgrade(config, "head")
        command.check(config)
        assert "analysis_checkpoints" in inspect(engine).get_table_names(schema=schema)
        assert "email_otps" not in inspect(engine).get_table_names(schema=schema)
        assert "password_hash" not in {
            column["name"]
            for column in inspect(engine).get_columns("users", schema=schema)
        }
        with Session(engine) as db:
            assert db.query(User).filter_by(email="existing@example.com").count() == 1
        command.downgrade(config, "a1b2c3d4e5f6")
        assert "analysis_runs" not in inspect(engine).get_table_names(schema=schema)
    finally:
        engine.dispose()

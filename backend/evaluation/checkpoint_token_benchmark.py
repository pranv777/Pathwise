"""Matched live token usage: checkpoint continuation versus full workflow restart.

Six trials: two fixed synthetic profiles, interrupted after 1, 2, and 3 stages.
No model responses are mocked. Resume a quota-blocked report with --resume.
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4


class PendingQuota(Exception):
    pass


def token_reduction(prefix, continuation, restart):
    if restart <= 0:
        raise ValueError("A measured nonzero restart baseline is required")
    return {
        "recovery_only_reduction": 1 - continuation / restart,
        "including_initial_work_reduction": 1
        - (prefix + continuation) / (prefix + restart),
    }


def summarize_pairs(trials):
    complete = [trial for trial in trials if trial.get("completed")]
    if not complete:
        return None
    totals = {
        phase: sum(trial["phases"][phase]["tokens"] for trial in complete)
        for phase in ("prefix", "recovery", "restart")
    }
    return {
        "completed_pairs": len(complete),
        "phase_tokens": totals,
        **token_reduction(totals["prefix"], totals["recovery"], totals["restart"]),
        "completed_stages_not_repeated": all(
            trial["completed_stages_not_repeated"] for trial in complete
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-wait-seconds", type=float, default=60)
    args = parser.parse_args()
    if args.output.exists() != args.resume:
        parser.error("Use a new output, or --resume with the retained report/database")

    from sqlalchemy import func, select
    from sqlalchemy.engine import make_url

    from app.admin.models import AgentRun
    from app.agents.analysis_checkpoint import AnalysisSaver
    from app.agents.analysis_workflow import RESULT_KEYS, STEPS, build_analysis_graph
    from app.auth.db import SessionLocal
    from app.auth.models import AnalysisRun, User
    from app.config import settings
    from app.llm_quota import QuotaDeferred
    from app.models.schemas import StudentProfile
    from app.utils.llm import get_llm
    from evaluation.local_capacity_benchmark import UsageObserver
    from evaluation.resume_benchmark import load_data, manifest, save

    if make_url(settings.database_url).host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Only an isolated local benchmark database is supported")
    observer = UsageObserver()
    transports = set()
    for temperature in (0.1, 0.2, 0.3, 0.5):
        transport = get_llm(temperature).client._client._client
        if id(transport) not in transports:
            transport.event_hooks["response"].append(observer.observe)
            transports.add(id(transport))
    stage_agents = dict(
        zip(
            STEPS,
            ("job_matching", "skill_gap", "learning", "interview"),
            strict=True,
        )
    )
    resumes, labels, jobs, _, _ = load_data()
    assignments = {}
    for pair in labels:
        resume_id, job_id = pair.split(":")
        assignments.setdefault(resume_id, job_id)
    if args.resume:
        report = json.loads(args.output.read_text())
        if (
            report["dataset_hashes"] != manifest()
            or report["model"] != settings.llm_model_name
        ):
            raise ValueError("Inputs/model differ from the retained experiment")
    else:
        trials = []
        for profile_index, case in enumerate(resumes[:2]):
            profile = StudentProfile(
                name="Synthetic checkpoint benchmark",
                skills=case["expected_skills"],
                projects=case.get("projects", []),
                experience=case.get("experience", []),
            )
            for prefix in (1, 2, 3):
                trials.append(
                    {
                        "id": f"{case['id']}-after-{prefix}",
                        "resume_id": case["id"],
                        "prefix_stages": prefix,
                        "inputs": {
                            "profile": profile.model_dump(),
                            "job": jobs[assignments[case["id"]]].model_dump(),
                        },
                        "order": ["prefix", "recovery", "restart"]
                        if (profile_index + prefix) % 2
                        else ["restart", "prefix", "recovery"],
                        "phases": {},
                        "attempt_history": [],
                        "completed": False,
                    }
                )
        report = {
            "created_at": datetime.now(UTC).isoformat(),
            "model": settings.llm_model_name,
            "dataset_hashes": manifest(),
            "planned_pairs": len(trials),
            "trials": trials,
            "protocol": "Real four-stage analysis from fixed gold profiles (resume parsing excluded). Stop after the declared stage boundary; reopen a fresh LangGraph/saver from PostgreSQL for continuation. A separate new run repeats all four stages from identical inputs. This simulates interruption at a checkpoint, not an actual provider outage or OS process crash.",
            "metric": "Reported prompt+completion tokens; recovery-only reduction = 1 - continuation/restart. Initial prefix cost excluded from recovery-only metric, and included in the separate whole-attempt comparison.",
            "quota_enabled": settings.quota_enabled,
            "labels_status": "Synthetic inputs; independently human-validated labels not required for this token comparison; answer quality not scored",
            "completed": False,
        }
        save(args.output, report)

    def ensure_run(trial, field):
        if field in trial:
            with SessionLocal() as db:
                if db.get(AnalysisRun, trial[field]) is None:
                    raise ValueError("Retained checkpoint database is missing")
            return trial[field]
        with SessionLocal() as db:
            if "user_id" not in trial:
                user = User(
                    email=f"checkpoint-benchmark-{uuid4().hex}@example.invalid",
                    name="Synthetic checkpoint user",
                )
                db.add(user)
                db.flush()
                trial["user_id"] = user.id
            run_id = str(uuid4())
            db.add(
                AnalysisRun(
                    id=run_id,
                    user_id=trial["user_id"],
                    inputs=json.dumps(trial["inputs"]),
                )
            )
            db.commit()
        trial[field] = run_id
        save(args.output, report)
        return run_id

    def execute(run_id, target):
        token = str(uuid4())
        with SessionLocal.begin() as db:
            run = db.get(AnalysisRun, run_id)
            user = db.get(User, run.user_id)
            if not user.email.startswith(
                "checkpoint-benchmark-"
            ) or not user.email.endswith("@example.invalid"):
                raise ValueError("Only owned synthetic experiment users may be resumed")
            run.lease_token = token
            run.lease_until = datetime.now(UTC) + timedelta(minutes=5)
            run.status = "running"
        graph = build_analysis_graph(AnalysisSaver(SessionLocal, run_id, token))
        config = {"configurable": {"thread_id": run_id}}
        try:
            while True:
                snapshot = graph.get_state(config)
                done = [
                    step
                    for step, key in zip(STEPS, RESULT_KEYS, strict=True)
                    if key in snapshot.values
                ]
                if len(done) >= target:
                    return done
                with SessionLocal() as db:
                    inputs = json.loads(db.get(AnalysisRun, run_id).inputs)
                try:
                    checkpoint = snapshot.config.get("configurable", {}).get(
                        "checkpoint_id"
                    )
                    graph.invoke(None if checkpoint else inputs, config)
                except QuotaDeferred as exc:
                    if (
                        observer.snapshot()["daily_limit_seen"]
                        or exc.retry_after_seconds > args.max_wait_seconds
                    ):
                        raise PendingQuota(
                            f"retry_after_seconds={exc.retry_after_seconds}"
                        ) from exc
                    time.sleep(exc.retry_after_seconds)
        finally:
            snapshot = graph.get_state(config)
            with SessionLocal.begin() as db:
                run = db.get(AnalysisRun, run_id)
                run.status = (
                    "completed"
                    if all(key in snapshot.values for key in RESULT_KEYS)
                    else "ready"
                )
                run.lease_token = None
                run.lease_until = None

    report.pop("stop_reason", None)
    try:
        for trial in report["trials"]:
            if trial["completed"]:
                continue
            for phase in trial["order"]:
                phase_state = trial["phases"].setdefault(
                    phase, {"tokens": 0, "completed": False}
                )
                if phase_state["completed"]:
                    continue
                field = "restart_run_id" if phase == "restart" else "checkpoint_run_id"
                run_id = ensure_run(trial, field)
                with SessionLocal() as db:
                    first_agent = db.scalar(select(func.max(AgentRun.id))) or 0
                before = observer.snapshot()["tokens"].get("total_tokens", 0)
                attempt = {"phase": phase, "started_at": datetime.now(UTC).isoformat()}
                try:
                    done = execute(
                        run_id, trial["prefix_stages"] if phase == "prefix" else 4
                    )
                    phase_state.update(completed=True, completed_steps=done)
                    attempt["status"] = "completed"
                except PendingQuota:
                    attempt["status"] = "quota_blocked"
                    report["stop_reason"] = "QuotaBlocked"
                finally:
                    tokens = (
                        observer.snapshot()["tokens"].get("total_tokens", 0) - before
                    )
                    phase_state["tokens"] += tokens
                    attempt["reported_tokens"] = tokens
                    trial["attempt_history"].append(attempt)
                    with SessionLocal() as db:
                        agents = list(
                            db.scalars(
                                select(AgentRun).where(AgentRun.id > first_agent)
                            )
                        )
                    phase_state.setdefault("executed_agents", []).extend(
                        agent.name for agent in agents
                    )
                    report["provider_metrics_latest_process"] = observer.snapshot()
                    save(args.output, report)
                    print(json.dumps({"trial": trial["id"], **attempt}), flush=True)
                if report.get("stop_reason"):
                    break
            if report.get("stop_reason"):
                break
            prefix_agents = {
                stage_agents[step] for step in STEPS[: trial["prefix_stages"]]
            }
            trial["completed_stages_not_repeated"] = not prefix_agents.intersection(
                trial["phases"]["recovery"]["executed_agents"]
            )
            trial["completed"] = True
            trial["reductions"] = token_reduction(
                *(
                    trial["phases"][phase]["tokens"]
                    for phase in ("prefix", "recovery", "restart")
                )
            )
            save(args.output, report)
    finally:
        report["completed"] = all(trial["completed"] for trial in report["trials"])
        report["metrics_partial"] = summarize_pairs(report["trials"])
        report["metrics"] = report["metrics_partial"] if report["completed"] else None
        report["finished_at"] = datetime.now(UTC).isoformat()
        save(args.output, report)


if __name__ == "__main__":
    main()

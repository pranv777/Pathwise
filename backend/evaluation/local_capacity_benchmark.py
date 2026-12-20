"""Live local sequential workflow benchmark with usage and quota accounting.

Point DATABASE_URL at an isolated local PostgreSQL database before running.
The --serve mode is an instrumented local server, never a production entrypoint.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import secrets
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock

import httpx


class UsageObserver:
    def __init__(self):
        self.lock = Lock()
        self.tokens: Counter[str] = Counter()
        self.statuses: Counter[str] = Counter()
        self.daily_limit_seen = False

    def observe(self, response: httpx.Response):
        response.read()
        try:
            body = response.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        usage = body.get("usage") or {}
        error = body.get("error") or {}
        message = str(error.get("message", "")) if isinstance(error, dict) else ""
        with self.lock:
            self.statuses[str(response.status_code)] += 1
            if isinstance(usage, dict):
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    value = usage.get(key)
                    if isinstance(value, int):
                        self.tokens[key] += value
            if response.status_code == 429 and any(
                phrase in message.lower()
                for phrase in ("tokens per day", "requests per day")
            ):
                self.daily_limit_seen = True

    def snapshot(self):
        with self.lock:
            return {
                "tokens": dict(self.tokens),
                "provider_http_statuses": dict(self.statuses),
                "daily_limit_seen": self.daily_limit_seen,
            }


def serve(port):
    import uvicorn

    from app.config import settings
    from app.main import app
    from app.utils.llm import get_llm
    from app.utils.structured import stats

    observer = UsageObserver()
    if settings.llm_provider != "groq":
        raise ValueError(
            "This instrumented benchmark expects the configured Groq model"
        )
    transports = set()
    for model_name in {settings.groq_model, settings.groq_fast_model} - {""}:
        for temperature in (0.1, 0.2, 0.3, 0.5):
            transport = get_llm(
                temperature, model_name=model_name
            ).client._client._client
            if id(transport) not in transports:
                transport.event_hooks["response"].append(observer.observe)
                transports.add(id(transport))

    @app.get("/__benchmark/metrics", include_in_schema=False)
    def metrics():
        return {**observer.snapshot(), "structured_output": dict(stats)}

    uvicorn.run(app, host="127.0.0.1", port=port)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serve", action="store_true")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--attempts", type=int, default=30)
    parser.add_argument("--token-budget", type=int, default=140000)
    parser.add_argument("--deadline-seconds", type=float, default=180)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.serve:
        serve(args.port)
        return
    if args.output is None or args.output.exists():
        parser.error("Provide a new --output filename; previous attempts are preserved")
    if (
        args.attempts < 1
        or args.token_budget < 1
        or not 20 <= args.deadline_seconds <= 600
    ):
        parser.error("Invalid sample size, token budget, or deadline")

    from sqlalchemy import func, select
    from sqlalchemy.engine import make_url

    from app.admin.models import AgentRun
    from app.auth.db import SessionLocal
    from app.config import settings
    from evaluation.resume_benchmark import load_data, manifest, save
    from evaluation.workflow_benchmark import run_case, summarize

    if make_url(settings.database_url).host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("Only an isolated local benchmark database is supported")
    resumes, labels, jobs, _, _ = load_data()
    assignments = {}
    for pair in labels:
        resume_id, job_id = pair.split(":")
        assignments.setdefault(resume_id, job_id)
    schedule = [index % len(resumes) for index in range(args.attempts)]
    random.Random(42).shuffle(schedule)
    rows: list[dict] = []
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "environment": "Local Windows HTTP backend and isolated Docker PostgreSQL; live external Groq and Google embedding APIs",
        "host": {
            "os": platform.system(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
        },
        "commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "model": settings.llm_model_name,
        "fast_model": settings.groq_fast_model,
        "embedding_model": settings.gemini_embedding_model,
        "dataset": "Existing synthetic development/regression resumes; labels are not independently human reviewed",
        "dataset_hashes_local_file_bytes": manifest(),
        "planned_attempts": args.attempts,
        "schedule_resume_ids": [resumes[index]["id"] for index in schedule],
        "protocol": {
            "concurrency": 1,
            "definition": "TXT upload/parsing/indexing, create plan, and all four saved analysis stages; Google sign-in and browser rendering excluded",
            "timing": "HTTP overhead, model execution and scheduled quota/retry waits included; setup, seeding and checkpoint verification excluded",
            "arrival": "Closed-loop sequential workflows with no cooldown between cases; fixed schedule shuffled with seed 42",
            "deadline_seconds": args.deadline_seconds,
            "quota_enabled": settings.quota_enabled,
            "tokens_per_minute": settings.groq_tokens_per_minute,
            "tokens_per_day": settings.groq_tokens_per_day,
            "stop_policy": "Stop on an observed provider daily limit, recorded token budget, or three consecutive failures. Retain every attempted case; never replace failures.",
            "token_budget": args.token_budget,
            "token_budget_note": "Checked between workflows; one workflow can exceed the threshold. Other applications sharing the provider quota are outside the isolated local admission ledger.",
            "percentiles": "Linear interpolation, separately for successful workflows and all attempts",
            "latency_scope": "Warm local service; not production or cold-start latency. Live provider quota is shared with other uses of the API key.",
        },
        "rows": rows,
        "completed": False,
    }
    save(args.output, report)
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    env = dict(
        os.environ,
        SEED_ON_STARTUP="true",
        ENVIRONMENT="development",
        JWT_SECRET_KEY=secrets.token_urlsafe(48),
        COOKIE_SECURE="false",
    )
    # The parent also signs only local test users, with the child's same key.
    settings.jwt_secret_key = env["JWT_SECRET_KEY"]
    log_path = args.output.with_name(args.output.stem + "_server.log")
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "evaluation.local_capacity_benchmark",
                "--serve",
                "--port",
                str(args.port),
            ],
            env=env,
            stdout=log,
            stderr=log,
            creationflags=flags,
        )
        try:
            base = f"http://127.0.0.1:{args.port}"
            with httpx.Client(base_url=base, timeout=5) as client:
                for _ in range(90):
                    try:
                        if client.get("/api/health").status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    if process.poll() is not None:
                        raise RuntimeError(
                            "Local server exited; inspect its private log"
                        )
                    time.sleep(1)
                else:
                    raise TimeoutError("Local benchmark server did not become healthy")
                with SessionLocal() as db:
                    first_agent_id = db.scalar(select(func.max(AgentRun.id))) or 0
                consecutive_failures = 0
                report["started_at"] = datetime.now(UTC).isoformat()
                for attempt_index, index in enumerate(schedule):
                    before = client.get("/__benchmark/metrics").json()
                    if before["daily_limit_seen"]:
                        report["stop_reason"] = "ProviderDailyQuota"
                        break
                    if before["tokens"].get("total_tokens", 0) >= args.token_budget:
                        report["stop_reason"] = "RecordedTokenBudget"
                        break
                    case = resumes[index]
                    row = run_case(
                        case,
                        jobs[assignments[case["id"]]].model_dump(),
                        base,
                        deadline_seconds=args.deadline_seconds,
                    )
                    after = client.get("/__benchmark/metrics").json()
                    row["attempt_index"] = attempt_index
                    row["token_usage"] = {
                        key: value - before["tokens"].get(key, 0)
                        for key, value in after["tokens"].items()
                    }
                    rows.append(row)
                    report["summary"] = summarize(rows)
                    report["provider_metrics"] = after
                    report["distinct_resumes_attempted"] = len(
                        {item["resume_id"] for item in rows}
                    )
                    save(args.output, report)
                    print(
                        json.dumps(
                            {
                                "attempt": len(rows),
                                "planned": args.attempts,
                                "resume_id": case["id"],
                                "success": row["success"],
                                "seconds": round(row["seconds"], 3),
                                "wait_seconds": row["wait_seconds"],
                                "total_tokens": after["tokens"].get("total_tokens", 0),
                            }
                        ),
                        flush=True,
                    )
                    consecutive_failures = (
                        0 if row["success"] else consecutive_failures + 1
                    )
                    if consecutive_failures >= 3:
                        report["stop_reason"] = "ThreeConsecutiveFailures"
                        break
                report["completed"] = len(rows) == args.attempts
                report["unattempted_cases"] = args.attempts - len(rows)
                report["finished_at"] = datetime.now(UTC).isoformat()
                with SessionLocal() as db:
                    agents = list(
                        db.scalars(select(AgentRun).where(AgentRun.id > first_agent_id))
                    )
                    failures = [agent for agent in agents if agent.status == "failed"]
                    report["agent_execution"] = {
                        "invocations": len(agents),
                        "failures": len(failures),
                        "failure_types": dict(
                            Counter(agent.error for agent in failures)
                        ),
                    }
                save(args.output, report)
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    main()

"""Local HTTP workflow measurements using real agents, JWT auth and PostgreSQL."""

from __future__ import annotations

import argparse
import json
import os
import platform
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import func, select

from app.admin.models import AgentRun
from app.auth.db import SessionLocal
from app.auth.models import User
from app.auth.security import create_access_token
from evaluation.resume_benchmark import load_data, percentile, save


def summarize(rows: list[dict]) -> dict:
    successful = [row["seconds"] for row in rows if row["success"]]
    return {
        "attempts": len(rows),
        "successes": len(successful),
        "success_rate": len(successful) / len(rows) if rows else None,
        "success_within_20_seconds_rate": sum(
            row["success"] and row["seconds"] <= 20 for row in rows
        )
        / len(rows)
        if rows
        else None,
        "median_successful_seconds": percentile(successful, 0.5),
        "p95_successful_seconds": percentile(successful, 0.95),
        "median_all_attempts_seconds": percentile(
            [row["seconds"] for row in rows], 0.5
        ),
        "p95_all_attempts_seconds": percentile([row["seconds"] for row in rows], 0.95),
        "checkpoint_read_and_replay_checks_passed": sum(
            row.get("checkpoint_verified", False) for row in rows
        ),
    }


def run_case(
    case: dict,
    job: dict,
    base_url: str,
    *,
    bearer_token: str | None = None,
    deadline_seconds: float = 180,
) -> dict:
    # Remote runs supply a real test-account token. Never create production
    # users or sign production credentials from a developer machine.
    token = bearer_token
    if token is None:
        if httpx.URL(base_url).host not in {"localhost", "127.0.0.1", "::1"}:
            raise ValueError("Remote benchmarks require a dedicated test-account token")
        user_email = f"benchmark-{uuid4().hex}@example.invalid"
        with SessionLocal() as db:
            user = User(email=user_email, name="Synthetic benchmark user")
            db.add(user)
            db.commit()
            token = create_access_token(user.id, user_email)
    row = {
        "resume_id": case["id"],
        "job_id": job["id"],
        "success": False,
        "requests": [],
        "wait_seconds": 0.0,
        "deadline_seconds": deadline_seconds,
    }
    with httpx.Client(
        base_url=base_url, headers={"Authorization": "Bearer " + token}, timeout=240
    ) as client:
        started = time.perf_counter()
        try:

            def wait(seconds):
                remaining = deadline_seconds - (time.perf_counter() - started)
                if remaining <= 0:
                    raise TimeoutError("Workflow deadline exceeded")
                pause = min(max(1, seconds), remaining)
                time.sleep(pause)
                row["wait_seconds"] += pause
                if time.perf_counter() - started >= deadline_seconds:
                    raise TimeoutError("Workflow deadline exceeded")

            def request(path, **kwargs):
                for _ in range(64):
                    before = time.perf_counter()
                    remaining = deadline_seconds - (before - started)
                    if remaining <= 0:
                        raise TimeoutError("Workflow deadline exceeded")
                    response = client.post(path, timeout=min(90, remaining), **kwargs)
                    row["requests"].append(
                        {
                            "path": path,
                            "status": response.status_code,
                            "seconds": time.perf_counter() - before,
                        }
                    )
                    if response.status_code == 429:
                        try:
                            delay = float(response.headers.get("retry-after", "5"))
                        except ValueError:
                            delay = 5
                        wait(delay)
                        continue
                    response.raise_for_status()
                    return response.json()
                raise TimeoutError("Request retry limit exceeded")

            row["failed_stage"] = "resume_upload"
            profile = request(
                "/api/resume/upload",
                files={"file": ("resume.txt", case["text"].encode(), "text/plain")},
            )["profile"]
            row["failed_stage"] = "create_workflow"
            run = request(
                "/api/analysis-runs",
                json={"run_id": str(uuid4()), "profile": profile, "job": job},
            )
            row["run_id"] = run["id"]
            for _ in range(64):
                row["checkpoint_id"] = run["checkpoint_id"]
                row["completed_steps"] = run["completed_steps"]
                if run["status"] in {"failed", "completed"}:
                    break
                if run["status"] == "waiting":
                    wait(run.get("retry_after_seconds") or 1)
                row["failed_stage"] = run["next_step"]
                run = request(
                    f"/api/analysis-runs/{run['id']}/resume",
                    json={"checkpoint_id": run["checkpoint_id"]},
                )
                if run["status"] == "failed":
                    row["error_type"] = "WorkflowStageFailed"
                    row["error_message"] = run.get("error", "")
                    break
            row["success"] = (
                run["status"] == "completed"
                and len(run["completed_steps"]) == 4
                and time.perf_counter() - started <= deadline_seconds
            )
            row["completed_steps"] = run["completed_steps"]
            row["checkpoint_id"] = run["checkpoint_id"]
            row["seconds"] = time.perf_counter() - started
            if row["success"]:
                row.pop("failed_stage", None)
                # These verification requests are outside the timed workflow.
                try:
                    fetched = client.get(f"/api/analysis-runs/{run['id']}", timeout=15)
                    replayed = client.post(
                        f"/api/analysis-runs/{run['id']}/resume",
                        json={"checkpoint_id": run["checkpoint_id"]},
                        timeout=15,
                    )
                    row["checkpoint_verified"] = all(
                        result.status_code == 200
                        and result.json()["checkpoint_id"] == run["checkpoint_id"]
                        and result.json()["status"] == "completed"
                        for result in (fetched, replayed)
                    )
                except httpx.RequestError:
                    row["checkpoint_verified"] = False
        except Exception as exc:  # noqa: BLE001 - every failed workflow is a measured outcome
            row["seconds"] = time.perf_counter() - started
            row["error_type"] = type(exc).__name__
            row["http_status"] = getattr(
                getattr(exc, "response", None), "status_code", None
            )
            response = getattr(exc, "response", None)
            if response is not None:
                row["retry_after"] = response.headers.get("retry-after")
    return row


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", type=int, default=6)
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1, 2])
    parser.add_argument("--cooldown", type=float, default=60)
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if args.cases < 1 or args.repeats < 1 or any(n < 1 for n in args.concurrency):
        parser.error("cases, repeats, and concurrency must be positive")
    report = json.loads(args.output.read_text(encoding="utf-8"))
    if not report.get("quality", {}).get("completed"):
        raise ValueError("Complete the quality phase before starting workflows")
    if "workflow" in report:
        raise ValueError(
            "Workflow outcomes already exist; preserve this run and use a new output file"
        )
    resumes, labels, jobs, _, _ = load_data()
    cases = resumes[: args.cases] * args.repeats
    assignments = {
        case["id"]: next(
            pair.split(":")[1] for pair in labels if pair.split(":")[0] == case["id"]
        )
        for case in cases
    }
    report["workflow"] = {
        "environment": "local HTTP backend and local Docker PostgreSQL, live external AI APIs",
        "host": {
            "os": platform.system(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
        },
        "definition": "TXT resume upload/parsing/indexing + create run + all four checkpointed analysis stages; Google login excluded",
        "arrival_pattern": "batches of 1 or 2 workflows; cooldown between batches is excluded from timings; no application rate limits disabled",
        "percentile_method": "linear interpolation, successful workflows and all attempts reported separately",
        "limitations": "Small synthetic smoke benchmark; no browser, Vercel proxy, Render cold start, or production capacity measurement",
        "cohorts": {},
        "cases_per_cohort": len(cases),
        "unique_resume_cases": min(args.cases, len(resumes)),
        "repeats_per_case": args.repeats,
    }
    server_log = args.output.with_name(args.output.stem + "_server.log")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with server_log.open("w", encoding="utf-8") as log:
        env = dict(os.environ, SEED_ON_STARTUP="false")
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
            ],
            env=env,
            stdout=log,
            stderr=log,
            creationflags=flags,
        )
        try:
            base_url = f"http://127.0.0.1:{args.port}"
            with httpx.Client(timeout=2) as probe:
                for _ in range(60):
                    try:
                        if probe.get(base_url + "/api/health").status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    if process.poll() is not None:
                        raise RuntimeError(
                            "Benchmark server exited; inspect its local log"
                        )
                    time.sleep(1)
                else:
                    raise TimeoutError("Benchmark server did not start")
            for concurrency in args.concurrency:
                with SessionLocal() as db:
                    first_agent_id = db.scalar(select(func.max(AgentRun.id))) or 0
                cohort = {"concurrency": concurrency, "rows": []}
                report["workflow"]["cohorts"][str(concurrency)] = cohort
                for offset in range(0, len(cases), concurrency):
                    remaining = args.cooldown
                    print(
                        json.dumps(
                            {
                                "event": "workflow_cooldown",
                                "seconds": remaining,
                                "concurrency": concurrency,
                            }
                        ),
                        flush=True,
                    )
                    while remaining > 0:
                        pause = min(remaining, 30)
                        time.sleep(pause)
                        remaining -= pause
                    batch = cases[offset : offset + concurrency]
                    with ThreadPoolExecutor(max_workers=concurrency) as executor:
                        futures = [
                            executor.submit(
                                run_case,
                                case,
                                jobs[assignments[case["id"]]].model_dump(),
                                base_url,
                            )
                            for case in batch
                        ]
                        for future in futures:
                            row = future.result()
                            cohort["rows"].append(row)
                            cohort["summary"] = summarize(cohort["rows"])
                            save(args.output, report)
                            print(
                                json.dumps(
                                    {
                                        "event": "workflow",
                                        "concurrency": concurrency,
                                        "resume_id": row["resume_id"],
                                        "success": row["success"],
                                        "seconds": round(row["seconds"], 3),
                                        "failed_stage": row.get("failed_stage"),
                                    }
                                ),
                                flush=True,
                            )
                with SessionLocal() as db:
                    runs = list(
                        db.scalars(select(AgentRun).where(AgentRun.id > first_agent_id))
                    )
                    failures = [run for run in runs if run.status == "failed"]
                    cohort["agent_execution"] = {
                        "invocations": len(runs),
                        "failures": len(failures),
                        "final_execution_failure_rate": len(failures) / len(runs)
                        if runs
                        else None,
                        "failure_types": {
                            name: sum(run.error == name for run in failures)
                            for name in sorted({run.error for run in failures})
                        },
                        "note": "Includes provider/API failures after application retries, not only JSON parsing failures.",
                    }
                save(args.output, report)
            report["workflow"]["completed"] = True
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

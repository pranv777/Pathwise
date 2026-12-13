"""Resume failed retry-run checkpoints without replacing initial benchmark outcomes."""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.admin.models import AgentRun
from app.auth.db import SessionLocal
from app.auth.models import AnalysisRun, User
from app.auth.security import create_access_token
from evaluation.resume_benchmark import save

STAGE_AGENTS = {
    "job_analysis": "job_matching",
    "skill_gaps": "skill_gap",
    "learning": "learning",
    "interview": "interview",
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--cooldown", type=float, default=60)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    if report.get("status") != "complete":
        raise ValueError("Finish the retry pass before checkpoint recovery")
    recoveries = report.setdefault("checkpoint_recoveries", [])
    attempted = {(row["concurrency"], row["original_index"]) for row in recoveries}
    targets = [
        (key, row)
        for key, cohort in report["cohorts"].items()
        for row in cohort["rows"]
        if not row["success"] and (key, row["original_index"]) not in attempted
    ]
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = args.report.with_name(args.report.stem + "_recovery_server.log")
    with log.open("a", encoding="utf-8") as stream:
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "app.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ],
            env=dict(os.environ, SEED_ON_STARTUP="false"),
            stdout=stream,
            stderr=stream,
            creationflags=flags,
        )
        try:
            base = f"http://127.0.0.1:{port}"
            with httpx.Client(timeout=2) as probe:
                for _ in range(60):
                    if server.poll() is not None:
                        raise RuntimeError("Recovery server exited")
                    try:
                        if probe.get(base + "/api/health").status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    time.sleep(1)
                else:
                    raise TimeoutError("Recovery server did not start")
            for key, failed in targets:
                result = {
                    "concurrency": key,
                    "original_index": failed["original_index"],
                    "resume_id": failed["resume_id"],
                    "success": False,
                    "recovery_type": "saved checkpoint, sequential after cooldown",
                }
                run_ids = [
                    match.group(1)
                    for request in failed["requests"]
                    if (
                        match := re.fullmatch(
                            r"/api/analysis-runs/([a-f0-9-]+)/resume", request["path"]
                        )
                    )
                ]
                if not run_ids:
                    result["error"] = (
                        "No saved run exists; no earlier successful stages can be recovered"
                    )
                    recoveries.append(result)
                    save(args.report, report)
                    continue
                run_id = run_ids[0]
                with SessionLocal() as db:
                    run = db.get(AnalysisRun, run_id)
                    if run is None:
                        raise ValueError(
                            "Checkpoint database is missing; cannot pretend to resume"
                        )
                    user = db.get(User, run.user_id)
                    if (
                        user is None
                        or not user.email.startswith("benchmark-")
                        or not user.email.endswith("@example.invalid")
                    ):
                        raise ValueError(
                            "Recovery is restricted to synthetic benchmark users"
                        )
                    token = create_access_token(user.id, user.email)
                remaining = args.cooldown
                print(
                    json.dumps(
                        {
                            "event": "recovery_cooldown",
                            "resume_id": failed["resume_id"],
                            "seconds": remaining,
                        }
                    ),
                    flush=True,
                )
                while remaining > 0:
                    pause = min(remaining, 30)
                    time.sleep(pause)
                    remaining -= pause
                with SessionLocal() as db:
                    first_id = db.scalar(select(func.max(AgentRun.id))) or 0
                with httpx.Client(
                    base_url=base,
                    headers={"Authorization": "Bearer " + token},
                    timeout=240,
                ) as client:
                    initial = client.get(f"/api/analysis-runs/{run_id}")
                    initial.raise_for_status()
                    current = initial.json()
                    result["completed_before"] = current["completed_steps"]
                    result["checkpoint_before"] = current["checkpoint_id"]
                    started = time.perf_counter()
                    try:
                        for _ in range(4 - len(current["completed_steps"])):
                            response = client.post(
                                f"/api/analysis-runs/{run_id}/resume",
                                json={"checkpoint_id": current["checkpoint_id"]},
                            )
                            response.raise_for_status()
                            current = response.json()
                            if current["status"] == "failed":
                                break
                        result["seconds_for_remaining_stages"] = (
                            time.perf_counter() - started
                        )
                        result["completed_after"] = current["completed_steps"]
                        result["success"] = (
                            current["status"] == "completed"
                            and len(current["completed_steps"]) == 4
                        )
                        result["checkpoint_after"] = current["checkpoint_id"]
                        if result["success"]:
                            replay = client.post(
                                f"/api/analysis-runs/{run_id}/resume",
                                json={"checkpoint_id": current["checkpoint_id"]},
                            )
                            result["replay_verified"] = (
                                replay.status_code == 200
                                and replay.json()["checkpoint_id"]
                                == current["checkpoint_id"]
                            )
                        else:
                            result["error"] = current["error"]
                    except httpx.HTTPError as exc:
                        result["seconds_for_remaining_stages"] = (
                            time.perf_counter() - started
                        )
                        result["error_type"] = type(exc).__name__
                with SessionLocal() as db:
                    agents = list(
                        db.scalars(select(AgentRun).where(AgentRun.id > first_id))
                    )
                    result["executed_agents"] = [agent.name for agent in agents]
                    previous_agents = {
                        STAGE_AGENTS[step] for step in result["completed_before"]
                    }
                    result[
                        "completed_stages_not_rerun"
                    ] = not previous_agents.intersection(result["executed_agents"])
                recoveries.append(result)
                save(args.report, report)
                print(
                    json.dumps({"event": "checkpoint_recovered", **result}), flush=True
                )
            completed = {
                (key, row["original_index"])
                for key, cohort in report["cohorts"].items()
                for row in cohort["rows"]
                if row["success"]
            }
            completed.update(
                (row["concurrency"], row["original_index"])
                for row in recoveries
                if row["success"]
            )
            original_successes = report["history"]["original_successes"]
            report["coverage_after_checkpoint_recovery"] = {
                "selected_scenarios_completed": len(completed),
                "selected_scenarios": report["selected_cases"],
                "all_original_scenarios_completed": len(completed) + original_successes,
                "all_original_scenarios": report["history"]["distinct_scenarios"],
            }
            save(args.report, report)
            lines = [
                "",
                "## Separate checkpoint recovery",
                "",
                "These follow-up recovery calls were sequential after cooldown and are not replacements for the concurrency-test outcomes. Recovery times include only the remaining stages, not the original end-to-end workflow.",
                "",
                "| Case | Steps already saved | Recovered | Remaining-stage time | Completed stages not rerun |",
                "|---|---:|---:|---:|---:|",
            ]
            for row in recoveries:
                value = row.get("seconds_for_remaining_stages")
                duration = f"{value:.2f} s" if value is not None else "undefined"
                lines.append(
                    f"| {row['resume_id']} | {len(row.get('completed_before', []))} | {row['success']} | {duration} | {row.get('completed_stages_not_rerun', False)} |"
                )
            coverage = report["coverage_after_checkpoint_recovery"]
            lines += [
                "",
                f"Selected scenarios completed after recovery: {coverage['selected_scenarios_completed']}/{coverage['selected_scenarios']}. Including the two old successes: {coverage['all_original_scenarios_completed']}/{coverage['all_original_scenarios']} original scenarios eventually completed. This eventual coverage does not change the initial retry pass's measured success rate or p95.",
            ]
            markdown = args.report.with_suffix(".md")
            original = markdown.read_text(encoding="utf-8").split(
                "\n## Separate checkpoint recovery"
            )[0]
            markdown.write_text(original + "\n".join(lines) + "\n", encoding="utf-8")
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()

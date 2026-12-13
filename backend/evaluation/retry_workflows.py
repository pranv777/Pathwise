"""Retry only quota-failed workflow scenarios; preserve all historical attempts."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import socket
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from sqlalchemy import func, select

from app.admin.models import AgentRun
from app.auth.db import SessionLocal
from app.config import settings
from app.rag.ingest import seed_if_empty
from evaluation.resume_benchmark import load_data, manifest, save
from evaluation.workflow_benchmark import run_case, summarize


def select_failed(source: dict) -> dict[str, list[dict]]:
    selected = {}
    for key, cohort in source["workflow"]["cohorts"].items():
        failures = [
            {"original_index": i, "original": row}
            for i, row in enumerate(cohort["rows"])
            if not row["success"]
        ]
        if failures:
            types = cohort["agent_execution"]["failure_types"]
            if set(types) != {"RateLimitError"} or types["RateLimitError"] != len(
                failures
            ):
                raise ValueError(
                    "Source failures are not exclusively confirmed quota failures"
                )
            selected[key] = failures
    return selected


def history(source: dict, cohorts: dict) -> dict:
    original = [
        (key, index, row)
        for key, cohort in source["workflow"]["cohorts"].items()
        for index, row in enumerate(cohort["rows"])
    ]
    retried = [(key, row) for key, cohort in cohorts.items() for row in cohort["rows"]]
    original_successes = sum(row["success"] for _, _, row in original)
    retry_successes = sum(row["success"] for _, row in retried)
    completed = {(key, index) for key, index, row in original if row["success"]}
    completed.update(
        (key, row["original_index"]) for key, row in retried if row["success"]
    )
    return {
        "original_attempts": len(original),
        "original_successes": original_successes,
        "original_failures": len(original) - original_successes,
        "retry_attempts": len(retried),
        "retry_successes": retry_successes,
        "all_attempts": len(original) + len(retried),
        "all_successes": original_successes + retry_successes,
        "all_attempt_success_rate": (original_successes + retry_successes)
        / (len(original) + len(retried))
        if original or retried
        else None,
        "distinct_scenarios": len(original),
        "eventually_completed_scenarios": len(completed),
    }


def write_report(path: Path, report: dict) -> None:
    totals = report["history"]
    lines = [
        "# Quota-failed workflow retries — 13 December 2026",
        "",
        "Only scenarios that failed with confirmed provider rate-limit errors were selected. The original two successful scenarios and all quality evaluations were skipped. The old temporary database was removed, so each selected scenario restarted end to end; this was not continuation from its old checkpoint.",
        "",
        f"Model: `{report['model']}`. Original dataset fingerprints matched. Environment: local HTTP backend, isolated local PostgreSQL/pgvector, real external AI APIs. Host: `{report['host']}`.",
        "",
        f"Inter-batch cooldown: {report['cooldown_seconds']} seconds, excluded from timing. Application rate limits and bounded retries were unchanged. Resume upload/parsing/indexing, creation and all four analysis stages were timed. Google login, test-user creation and server startup were excluded.",
        "",
        "## New retry attempts only",
        "",
        "| Concurrent workflows | Successful / attempted | Success rate | Median successful | p95 successful | p95 all attempts | Checkpoint read/replay passed |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]

    def duration(value):
        return "undefined" if value is None else f"{value:.2f} s"

    for key, cohort in report["cohorts"].items():
        s = summarize(cohort["rows"])
        rate = (
            f"{100 * s['success_rate']:.2f}%"
            if s["success_rate"] is not None
            else "undefined"
        )
        lines.append(
            f"| {key} | {s['successes']}/{s['attempts']} | {rate} | {duration(s['median_successful_seconds'])} | {duration(s['p95_successful_seconds'])} | {duration(s['p95_all_attempts_seconds'])} | {s['checkpoint_read_and_replay_checks_passed']} |"
        )
    lines += [
        "",
        "## Historical accounting",
        "",
        f"Original run: {totals['original_successes']}/{totals['original_attempts']} completed, with {totals['original_failures']} quota failures. New retry pass: {totals['retry_successes']}/{totals['retry_attempts']} completed. Across both sessions: {totals['all_successes']}/{totals['all_attempts']} successful attempts; no original failure was removed or replaced.",
        "",
        f"Distinct scenarios completed before any separate checkpoint recovery: {totals['eventually_completed_scenarios']}/{totals['distinct_scenarios']}. Coverage is not a first-attempt reliability rate. The two old successful cases are retained but were not rerun, and their durations are not pooled into the new retry-only percentiles.",
        "",
        "## Limits of this measurement",
        "",
        "These small, selected synthetic samples measure local warm-backend behavior after quota recovery. They do not establish maximum supported concurrency, sustained deployed capacity, or production p95. Percentiles use linear interpolation over successful retries only; raw durations and failures remain in the JSON.",
        "",
        f"Run status: {report['status']}. Remaining selected scenarios: {report['remaining_cases']}.",
    ]
    path.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cooldown", type=float, default=60)
    args = parser.parse_args()
    if args.cooldown < 0 or args.source.resolve() == args.output.resolve():
        parser.error("Use a new output file and a nonnegative cooldown")
    source_bytes = args.source.read_bytes()
    source = json.loads(source_bytes)
    source_hash = hashlib.sha256(source_bytes).hexdigest()
    if (
        source["model"] != settings.llm_model_name
        or source["manifest_sha256"] != manifest()
    ):
        raise ValueError(
            "The model or benchmark inputs changed; cannot silently retry different cases"
        )
    selected = select_failed(source)
    report = (
        json.loads(args.output.read_text(encoding="utf-8"))
        if args.output.exists()
        else {
            "source": str(args.source),
            "source_sha256": source_hash,
            "manifest_sha256": manifest(),
            "model": settings.llm_model_name,
            "host": {
                "os": platform.system(),
                "python": platform.python_version(),
                "logical_cpus": os.cpu_count(),
            },
            "cooldown_seconds": args.cooldown,
            "selected_cases": sum(map(len, selected.values())),
            "status": "running",
            "cohorts": {},
        }
    )
    if report["source_sha256"] != source_hash:
        raise ValueError("Source report changed; preserve previous retry outcomes")
    resumes, _, jobs, _, _ = load_data()
    cases = {case["id"]: case for case in resumes}
    print(
        json.dumps(
            {
                "event": "retry_selection",
                "cases": report["selected_cases"],
                "by_concurrency": {k: len(v) for k, v in selected.items()},
            }
        ),
        flush=True,
    )
    print(json.dumps({"event": "seed", "result": seed_if_empty()}), flush=True)
    with socket.socket() as socket_:
        socket_.bind(("127.0.0.1", 0))
        port = socket_.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    log_path = args.output.with_name(args.output.stem + "_server.log")
    flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    with log_path.open("a", encoding="utf-8") as log:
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
            stdout=log,
            stderr=log,
            creationflags=flags,
        )
        try:
            with httpx.Client(timeout=2) as probe:
                for _ in range(60):
                    if server.poll() is not None:
                        raise RuntimeError("Local benchmark server exited")
                    try:
                        if probe.get(base + "/api/health").status_code == 200:
                            break
                    except httpx.RequestError:
                        pass
                    time.sleep(1)
                else:
                    raise TimeoutError("Local benchmark server did not start")
            for key, tasks in selected.items():
                concurrency = int(key)
                cohort = report["cohorts"].setdefault(
                    key, {"concurrency": concurrency, "rows": []}
                )
                done = {row["original_index"] for row in cohort["rows"]}
                pending = [task for task in tasks if task["original_index"] not in done]
                with SessionLocal() as db:
                    first_id = db.scalar(select(func.max(AgentRun.id))) or 0
                for offset in range(0, len(pending), concurrency):
                    remaining = args.cooldown
                    print(
                        json.dumps(
                            {
                                "event": "cooldown",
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
                    batch = pending[offset : offset + concurrency]
                    with ThreadPoolExecutor(max_workers=concurrency) as executor:
                        futures = [
                            (
                                task,
                                executor.submit(
                                    run_case,
                                    cases[task["original"]["resume_id"]],
                                    jobs[task["original"]["job_id"]].model_dump(),
                                    base,
                                ),
                            )
                            for task in batch
                        ]
                        for task, future in futures:
                            row = future.result()
                            row.update(
                                original_index=task["original_index"],
                                original_failed_stage=task["original"].get(
                                    "failed_stage"
                                ),
                                actual_batch_size=len(batch),
                            )
                            cohort["rows"].append(row)
                            cohort["summary"] = summarize(cohort["rows"])
                            report["history"] = history(source, report["cohorts"])
                            report["remaining_cases"] = (
                                report["selected_cases"]
                                - report["history"]["retry_attempts"]
                            )
                            save(args.output, report)
                            write_report(args.output, report)
                            print(
                                json.dumps(
                                    {
                                        "event": "retried_workflow",
                                        "concurrency": concurrency,
                                        "original_index": row["original_index"],
                                        "resume_id": row["resume_id"],
                                        "success": row["success"],
                                        "seconds": round(row["seconds"], 3),
                                        "checkpoint_verified": row.get(
                                            "checkpoint_verified", False
                                        ),
                                    }
                                ),
                                flush=True,
                            )
                with SessionLocal() as db:
                    runs = list(
                        db.scalars(select(AgentRun).where(AgentRun.id > first_id))
                    )
                    failed = [run for run in runs if run.status == "failed"]
                    cohort.setdefault("agent_execution_segments", []).append(
                        {
                            "invocations": len(runs),
                            "failures": len(failed),
                            "failure_types": {
                                name: sum(run.error == name for run in failed)
                                for name in sorted({run.error for run in failed})
                            },
                        }
                    )
                save(args.output, report)
            report["status"] = "complete"
            report["history"] = history(source, report["cohorts"])
            report["remaining_cases"] = (
                report["selected_cases"] - report["history"]["retry_attempts"]
            )
            save(args.output, report)
            write_report(args.output, report)
            assert hashlib.sha256(args.source.read_bytes()).hexdigest() == source_hash
            print(
                json.dumps(
                    {
                        "event": "retry_complete",
                        "history": report["history"],
                        "cohorts": {
                            k: v["summary"] for k, v in report["cohorts"].items()
                        },
                    }
                ),
                flush=True,
            )
        finally:
            server.terminate()
            try:
                server.wait(timeout=15)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait()


if __name__ == "__main__":
    main()

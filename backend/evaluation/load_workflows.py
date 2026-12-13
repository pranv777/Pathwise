"""Closed-loop deployed load test, including quota waits and failed attempts.

Requires dedicated test-account JWTs in PATHWISE_BENCHMARK_TOKENS (one per line).
Run only after the target deployment contains the changes under test.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path

import httpx

from evaluation.resume_benchmark import DATA, load_data, save
from evaluation.workflow_benchmark import run_case, summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument(
        "--deployment", required=True, help="Deployed commit or release identifier"
    )
    parser.add_argument(
        "--cases", type=int, default=6, help="Attempts per concurrency cohort"
    )
    parser.add_argument("--concurrency", type=int, nargs="+", default=[1])
    parser.add_argument("--deadline-seconds", type=float, default=180)
    args = parser.parse_args()
    if args.cases < 1 or any(n < 1 or n > args.cases for n in args.concurrency):
        parser.error("Each concurrency must be positive and no greater than cases")
    if not 20 <= args.deadline_seconds <= 600:
        parser.error("deadline-seconds must be between 20 and 600")
    if args.output.exists():
        parser.error(
            "Output already exists; preserve previous attempts with a new filename"
        )
    tokens = [
        value.strip()
        for value in os.environ.get(
            "PATHWISE_BENCHMARK_TOKENS", os.environ.get("PATHWISE_BENCHMARK_TOKEN", "")
        ).splitlines()
        if value.strip()
    ]
    tokens = list(dict.fromkeys(tokens))
    if len(set(tokens)) < max(args.concurrency):
        parser.error(
            "Provide one distinct dedicated account token per worker in PATHWISE_BENCHMARK_TOKENS (newline separated); a single token supports concurrency 1"
        )
    url = httpx.URL(args.base_url)
    if url.scheme != "https" and url.host not in {"127.0.0.1", "localhost", "::1"}:
        parser.error("Remote targets require HTTPS")
    if (
        url.username
        or url.password
        or url.query
        or url.fragment
        or url.path not in {"", "/"}
    ):
        parser.error("Use the application origin without credentials, query, or path")
    resumes, labels, jobs, _, _ = load_data()
    assignments = {}
    for pair in labels:
        resume_id, job_id = pair.split(":")
        assignments.setdefault(resume_id, job_id)
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "base_url": str(url),
        "deployment_identifier_supplied_by_operator": args.deployment,
        "dataset": "existing synthetic benchmark; labels not independently human reviewed",
        "dataset_hashes": {
            name: hashlib.sha256((DATA / name).read_bytes()).hexdigest()
            for name in ("resumes.json", "labels.json")
        },
        "protocol": {
            "definition": "TXT upload/parsing/indexing plus four saved analysis stages; login excluded",
            "arrival": "closed-loop fixed worker pool, no cooldown or prewarm; first request includes any cold start",
            "timing": "all HTTP calls, model execution, quota/retry waits included; checkpoint verification excluded",
            "deadline_seconds": args.deadline_seconds,
            "percentiles": "linear interpolation; successes and all attempts reported separately",
            "limits": "API traffic through the origin, not browser rendering; one dedicated account per worker (operator must verify distinct users); assigned concurrency is an upper bound as the cohort drains",
            "sample_caution": "p95 is provisional with fewer than 100 attempts per cohort",
        },
        "cohorts": {},
        "completed": False,
    }
    save(args.output, report)
    for concurrency in args.concurrency:
        cohort = {"concurrency": concurrency, "rows": []}
        report["cohorts"][str(concurrency)] = cohort
        # Only one cohort runs at a time. A failed attempt is retained and is
        # never replaced by its later successful retry.
        worker = threading.local()
        available_tokens = iter(tokens[:concurrency])

        def assign_account(worker=worker, available_tokens=available_tokens):
            worker.token = next(available_tokens)

        def execute(index, worker=worker):
            case = resumes[index % len(resumes)]
            return run_case(
                case,
                jobs[assignments[case["id"]]].model_dump(),
                args.base_url,
                bearer_token=worker.token,
                deadline_seconds=args.deadline_seconds,
            )

        with ThreadPoolExecutor(
            max_workers=concurrency, initializer=assign_account
        ) as pool:
            futures = {
                pool.submit(execute, index): index for index in range(args.cases)
            }
            for future in as_completed(futures):
                row = future.result()
                row["attempt_index"] = futures[future]
                cohort["rows"].append(row)
                cohort["summary"] = summarize(cohort["rows"])
                save(args.output, report)
                print(
                    json.dumps(
                        {
                            "concurrency": concurrency,
                            "attempt": row["attempt_index"],
                            "success": row["success"],
                            "seconds": round(row["seconds"], 3),
                        }
                    ),
                    flush=True,
                )
    report["completed"] = True
    save(args.output, report)


if __name__ == "__main__":
    main()

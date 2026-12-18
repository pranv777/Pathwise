"""Evaluate the unchanged production routing decision on frozen synthetic cases."""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path


def route_metrics(rows, classes):
    matrix = {label: dict.fromkeys([*classes, "failed"], 0) for label in classes}
    for row in rows:
        matrix[row["expected"]][row.get("prediction", "failed")] += 1
    scores = {}
    for label in classes:
        tp = matrix[label][label]
        support = sum(matrix[label].values())
        predicted = sum(matrix[actual][label] for actual in classes)
        precision = tp / predicted if predicted else 0
        recall = tp / support if support else 0
        scores[label] = {
            "support": support,
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall)
            if precision + recall
            else 0,
        }
    return {
        "evaluated_cases": len(rows),
        "accuracy": sum(matrix[label][label] for label in classes) / len(rows)
        if rows
        else None,
        "macro_f1": sum(score["f1"] for score in scores.values()) / len(classes)
        if rows
        else None,
        "per_class": scores,
        "confusion_matrix": matrix,
    }


def schedule_cases(cases):
    # Each six-case block covers every route; class coverage does not depend on
    # reaching the end of one class before an external quota stops the run.
    groups = {}
    for case in cases:
        groups.setdefault(case["expected"], []).append(case)
    rng = random.Random(42)
    for group in groups.values():
        rng.shuffle(group)
    schedule = []
    for block in zip(*groups.values(), strict=True):
        block = list(block)
        rng.shuffle(block)
        schedule.extend(block)
    return schedule


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--max-wait-seconds", type=float, default=20)
    args = parser.parse_args()
    if args.output.exists() != args.resume:
        parser.error("Use a new result file, or --resume with the retained results")

    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
    from sqlalchemy.engine import make_url

    from app.agents.orchestrator import ROUTER_SYSTEM_PROMPT, VALID_ROUTES
    from app.config import settings
    from app.llm_quota import QuotaDeferred
    from app.models.llm_outputs import RouteOut
    from app.utils.llm import get_llm
    from app.utils.structured import invoke_json
    from evaluation.local_capacity_benchmark import UsageObserver
    from evaluation.resume_benchmark import save

    if make_url(settings.database_url).host not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Use an isolated local database for quota admission")
    root = Path(__file__).parent / "data" / "routing_v1"
    content = (root / "cases.json").read_bytes().replace(b"\r\n", b"\n")
    frozen = json.loads((root / "manifest.json").read_text())
    assert hashlib.sha256(content).hexdigest() == frozen["sha256_LF"]
    cases = json.loads(content)
    classes = sorted(VALID_ROUTES)
    observer = UsageObserver()
    get_llm(0.1).client._client._client.event_hooks["response"].append(observer.observe)
    report = {
        "created_at": datetime.now(UTC).isoformat(),
        "model": settings.llm_model_name,
        "labels_status": frozen["labels_status"],
        "dataset_sha256_LF": frozen["sha256_LF"],
        "router_prompt_sha256": hashlib.sha256(
            ROUTER_SYSTEM_PROMPT.encode()
        ).hexdigest(),
        "protocol": "Production router prompt, RouteOut schema, invoke_json, temperature 0.1, and invalid-route fallback; no downstream agents or tools executed",
        "planned_cases": len(cases),
        "class_support_planned": dict(Counter(case["expected"] for case in cases)),
        "rows": [],
        "attempts": [],
        "completed": False,
    }
    if args.resume:
        retained = json.loads(args.output.read_text())
        for field in ("model", "dataset_sha256_LF", "router_prompt_sha256"):
            if retained[field] != report[field]:
                raise ValueError(f"Cannot resume a different {field}")
        report = retained
        if report.get("stop_reason"):
            report.setdefault("pause_history", []).append(
                {
                    "stop_reason": report.pop("stop_reason"),
                    "finished_at": report.get("finished_at"),
                }
            )
    rows = report["rows"]
    attempts = report["attempts"]
    scored_ids = {row["id"] for row in rows}
    previous_usage = report.get("provider_metrics", {})

    def accumulated_usage(current):
        result = {
            "daily_limit_seen": previous_usage.get("daily_limit_seen", False)
            or current["daily_limit_seen"]
        }
        for field in ("tokens", "provider_http_statuses"):
            counts = Counter(previous_usage.get(field, {}))
            counts.update(current[field])
            result[field] = dict(counts)
        return result

    save(args.output, report)
    for case in schedule_cases(cases):
        if case["id"] in scored_ids:
            continue
        history = [
            HumanMessage(content=item["content"])
            if item["role"] == "user"
            else AIMessage(content=item["content"])
            for item in case["history"]
        ]
        messages = [
            SystemMessage(content=ROUTER_SYSTEM_PROMPT),
            *history,
            HumanMessage(content=case["message"]),
        ]
        while True:
            before = observer.snapshot()
            started = time.perf_counter()
            attempt = {"id": case["id"], "expected": case["expected"]}
            try:
                routed = invoke_json(RouteOut, messages, 0.1)
                attempt.update(
                    prediction=routed.route
                    if routed.route in VALID_ROUTES
                    else "rag_answer",
                    raw_route=routed.route,
                    category=case["category"],
                    status="predicted",
                )
                rows.append(attempt)
            except QuotaDeferred as exc:
                attempt.update(
                    status="quota_blocked", retry_after_seconds=exc.retry_after_seconds
                )
            except Exception as exc:  # noqa: BLE001 - retain live execution failures
                attempt.update(status="execution_failed", error_type=type(exc).__name__)
                rows.append(attempt)
            attempt["seconds"] = time.perf_counter() - started
            after = observer.snapshot()
            attempt["reported_tokens"] = after["tokens"].get(
                "total_tokens", 0
            ) - before["tokens"].get("total_tokens", 0)
            attempts.append(attempt)
            report["provider_metrics"] = accumulated_usage(after)
            report["metrics_partial"] = route_metrics(rows, classes)
            save(args.output, report)
            print(
                json.dumps(
                    {
                        "case": case["id"],
                        "status": attempt["status"],
                        "evaluated": len(rows),
                        "tokens": after["tokens"].get("total_tokens", 0),
                    }
                ),
                flush=True,
            )
            if attempt["status"] != "quota_blocked":
                break
            if (
                after["daily_limit_seen"]
                or attempt["retry_after_seconds"] > args.max_wait_seconds
            ):
                report["stop_reason"] = (
                    "ProviderDailyQuota"
                    if after["daily_limit_seen"]
                    else "AdmissionWaitExceedsRunLimit"
                )
                break
            time.sleep(attempt["retry_after_seconds"])
        if report.get("stop_reason"):
            break
    report["completed"] = len(rows) == len(cases)
    report["metrics"] = route_metrics(rows, classes) if report["completed"] else None
    report["unscored_cases"] = len(cases) - len(rows)
    report["finished_at"] = datetime.now(UTC).isoformat()
    save(args.output, report)


if __name__ == "__main__":
    main()

"""Render benchmark evidence and limitations without inventing resume claims."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from evaluation.resume_benchmark import (
    classification_metrics,
    retrieval_metrics,
    skill_metrics,
)


def percent(value):
    return "undefined" if value is None else f"{value * 100:.2f}%"


def seconds(value):
    return "undefined" if value is None else f"{value:.2f} s"


def number(value):
    return "undefined" if value is None else f"{value:.4f}"


def render(report: dict) -> str:
    quality = report["quality"]
    skills = skill_metrics(quality["resumes"])
    successful_skills = skill_metrics(
        [row for row in quality["resumes"] if row["success"]]
    )
    matches = classification_metrics(quality["matches"])
    successful_matches = classification_metrics(
        [row for row in quality["matches"] if row["success"]]
    )
    retrieval = retrieval_metrics(quality["retrieval"], "vector_sources")
    keyword = retrieval_metrics(quality["retrieval"], "keyword_sources")
    failures = Counter(
        row.get("error_type")
        for row in quality["resumes"] + quality["matches"]
        if not row["success"]
    )
    if quality.get("completed") and report.get("workflow", {}).get("completed"):
        status = "complete"
    elif quality.get("completed"):
        status = "quality complete; workflow measurements not run"
    elif "retrieval" in quality.get("completed_phases", []):
        status = (
            "retrieval complete; resume, matching and workflow measurements not run"
        )
    else:
        status = "partial — some measurements are still pending"
    lines = [
        "# Pathwise measured resume benchmark — 12 December 2026",
        "Run status: " + status + ".",
        "Live external AI calls with the existing synthetic dataset. Labels are not independently human validated, and the queries are not an independently held-out benchmark. No model prompts or labels were tuned against this run.",
        f"Model: `{report['model']}`. Embeddings: `{report['embedding_model']}`. One attempt per resume/pair, retaining the application's internal retries. Dataset SHA-256 fingerprints and per-case outcomes are in the accompanying JSON.",
        "## Quality results",
        "| Metric | All attempts (failures included) | Successful calls only |",
        "|---|---:|---:|",
        f"| Resume skill precision | {percent(skills['precision'])} | {percent(successful_skills['precision'])} |",
        f"| Resume skill recall | {percent(skills['recall'])} | {percent(successful_skills['recall'])} |",
        f"| Resume skill macro-F1 | {percent(skills['f1'])} | {percent(successful_skills['f1'])} |",
        f"| Job-match macro-F1 | {percent(matches['macro_f1'])} | {percent(successful_matches['macro_f1'])} |",
        f"| Job-match band accuracy | {percent(matches['accuracy'])} | {percent(successful_matches['accuracy'])} |",
        f"Resume calls completed: **{skills['successes']}/{skills['attempts']}**. Job-match calls completed: **{matches['successes']}/{matches['attempts']}**. Failure types: `{dict(failures)}`.",
        "Skills use case-insensitive exact string matching, macro-averaged over resumes; synonyms are not merged. Missing labels for inferred project skills may penalize precision. A failed parse contributes zero precision, recall and F1. Matching uses gold input profiles to isolate match quality, with bands low <40, medium 40–69, high ≥70. Failed predictions count as false negatives for their true class.",
        "### Confusion matrix",
        "Rows are expected bands; columns are predicted bands. Failed calls remain visible.",
        "| Expected | Low | Medium | High | Failed |",
        "|---|---:|---:|---:|---:|",
    ]
    for label, counts in matches["confusion_matrix"].items():
        lines.append(
            f"| {label} | {counts['low']} | {counts['medium']} | {counts['high']} | {counts['failed']} |"
        )
    lines += [
        "## Retrieval and baseline",
        "| Method | Queries | Hit Rate@3 | Recall@3 | MRR within top 3 |",
        "|---|---:|---:|---:|---:|",
        f"| Vector retrieval | {retrieval['queries']} | {percent(retrieval['hit_rate@3'])} | {percent(retrieval['recall@3'])} | {number(retrieval['mrr'])} |",
        f"| TF-IDF cosine keyword baseline | {keyword['queries']} | {percent(keyword['hit_rate@3'])} | {percent(keyword['recall@3'])} | {number(keyword['mrr'])} |",
        f"Both methods use the same {report.get('corpus_documents', 13)} source documents and document-type filters. Hit Rate@3 counts queries with any relevant source; Recall@3 measures the fraction of all expected sources retrieved. Empty/error retrievals count as zero. These values are not comparable across different corpora or query sets.",
    ]
    if "workflow" in report:
        workflow = report["workflow"]
        lines += [
            "## Local workflow performance",
            workflow["environment"] + ".",
            workflow["definition"] + ".",
            workflow["arrival_pattern"] + ".",
            workflow["limitations"] + ".",
            f"Host: `{workflow['host']}`.",
            "| Concurrent workflows | Successful/attempted | Success rate | Median successful | p95 successful | p95 all attempts |",
            "|---|---:|---:|---:|---:|---:|",
        ]
        for concurrency, cohort in workflow["cohorts"].items():
            summary = cohort["summary"]
            lines.append(
                f"| {concurrency} | {summary['successes']}/{summary['attempts']} | {percent(summary['success_rate'])} | {seconds(summary['median_successful_seconds'])} | {seconds(summary['p95_successful_seconds'])} | {seconds(summary['p95_all_attempts_seconds'])} |"
            )
        lines += [
            "These are warm local HTTP measurements with real network calls to the AI providers. User creation and inter-batch cooldown are excluded. Resume parsing/indexing, HTTP requests, checkpoint writes and all four analysis stages are included. No mocked agent outputs or disabled rate limits were used. Failed workflows were not rerun to replace their results. Percentiles use linear interpolation; these small samples do not establish production p95 or maximum supported concurrency.",
            "### Workflow failure and checkpoint evidence",
        ]
        for concurrency, cohort in workflow["cohorts"].items():
            failed_stages = Counter(
                row.get("failed_stage") for row in cohort["rows"] if not row["success"]
            )
            execution = cohort.get("agent_execution", {})
            lines.append(
                f"- Concurrency {concurrency}: failed stages `{dict(failed_stages)}`; final agent execution failures `{execution.get('failures')}/{execution.get('invocations')}` ({percent(execution.get('final_execution_failure_rate'))}); checkpoint GET/replay checks passed for {cohort['summary']['checkpoint_read_and_replay_checks_passed']} completed workflows."
            )
        lines.append(
            "Agent execution failures include provider/API errors after the application's normal retries; they are not equivalent to schema-parser failure rates. Checkpoint GET/replay verifies persisted completion and idempotent replay, not recovery from every possible fault."
        )
    lines += [
        "## Interpreting these results for a resume",
        "Use the overall scores and state the synthetic sample sizes. Compare retrieval methods only on the same corpus and query set. These local samples do not establish deployed capacity or production p95. Inspect the recorded failure categories before making a reliability claim.",
    ]
    if report.get("diagnostic_calls_excluded_from_scores"):
        lines += [
            "## Separate diagnostic (excluded from scores)",
            (
                "The scored outcomes above were not replaced by diagnostic calls. "
                "A later synthetic resume call reproduced this provider response:"
            ),
            "```json\n"
            + json.dumps(report["diagnostic_calls_excluded_from_scores"], indent=2)
            + "\n```",
            (
                "This confirms an invalid tool-call failure in the current structured-output path. "
                "It does not establish that every HTTP 400 had exactly the same cause. "
                "Fix and validate that path before rerunning a separately identified benchmark."
            ),
        ]
    parts = []
    previous = ""
    for line in lines:
        if parts:
            parts.append(
                "\n" if previous.startswith("|") and line.startswith("|") else "\n\n"
            )
        parts.append(line)
        previous = line
    return "".join(parts) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = json.loads(args.input.read_text(encoding="utf-8"))
    args.output.write_text(render(report), encoding="utf-8")
    print(str(args.output))


if __name__ == "__main__":
    main()

"""Generate an honest before/after regression report plus separate challenge results."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from evaluation.benchmark_report import percent, seconds
from evaluation.resume_benchmark import classification_metrics, skill_metrics


def compare(before: dict, after: dict, challenge: dict) -> str:
    if (
        before["manifest_sha256"] != after["manifest_sha256"]
        or before["model"] != after["model"]
    ):
        raise ValueError("Before/after comparisons require identical inputs and model")
    if not after["quality"].get("completed") or not after.get("workflow", {}).get(
        "completed"
    ):
        raise ValueError("Finish quality and workflow measurements before comparing")
    skills = [skill_metrics(r["quality"]["resumes"]) for r in (before, after)]
    matches = [classification_metrics(r["quality"]["matches"]) for r in (before, after)]
    lines = [
        "# Pathwise improvement validation",
        "## Changes",
        "Native strict JSON Schema replaces Groq function calling for structured output. Pydantic validates the returned JSON. Provider errors, output errors and final execution failures are counted separately. Retries are bounded and honor Retry-After; permanent request/auth errors and refusals are not retried. The SDK does not add another retry budget.",
        "Job matching now uses explicit requirements, project evidence, experience and bonus weights, with limits for missing core capabilities. Shared query embeddings use a bounded in-memory cache; result sets still read PostgreSQL on every call and private queries bypass the cache.",
        "## Same-input regression comparison",
        f"Model: `{after['model']}`. Dataset SHA-256 fingerprints match exactly. Both runs use 27 synthetic resumes, 82 labeled pairs and 13 retrieval queries. This original dataset has informed development and is not an unseen holdout. Failed calls remain in denominators.",
        "| Metric | Before | After |",
        "|---|---:|---:|",
    ]
    for key in ("precision", "recall", "f1"):
        lines.append(
            f"| Resume skill {key} | {percent(skills[0][key])} | {percent(skills[1][key])} |"
        )
    lines.append(
        f"| Resume calls completed | {skills[0]['successes']}/{skills[0]['attempts']} | {skills[1]['successes']}/{skills[1]['attempts']} |"
    )
    for key in ("macro_f1", "accuracy"):
        lines.append(
            f"| Job-match {key} | {percent(matches[0][key])} | {percent(matches[1][key])} |"
        )
    lines.append(
        f"| Job-match calls completed | {matches[0]['successes']}/{matches[0]['attempts']} | {matches[1]['successes']}/{matches[1]['attempts']} |"
    )
    lines += [
        "## Real local HTTP workflow measurements",
        "The timer includes TXT upload, resume extraction/indexing, creation of a preparation run, and all four checkpointed analysis stages. Authentication is exercised with synthetic-user JWTs; Google login is excluded. Real AI API calls and normal application rate limits are used. Inter-batch cooldown and user creation are outside the timer.",
        "| Concurrency | Before completion | After completion | Before successful median / p95 | After successful median / p95 |",
        "|---|---:|---:|---:|---:|",
    ]
    for key, cohort in after["workflow"]["cohorts"].items():
        previous = before["workflow"]["cohorts"][key]["summary"]
        current = cohort["summary"]
        lines.append(
            f"| {key} | {previous['successes']}/{previous['attempts']} ({percent(previous['success_rate'])}) | {current['successes']}/{current['attempts']} ({percent(current['success_rate'])}) | {seconds(previous['median_successful_seconds'])} / {seconds(previous['p95_successful_seconds'])} | {seconds(current['median_successful_seconds'])} / {seconds(current['p95_successful_seconds'])} |"
        )
    checks = sum(
        c["summary"]["checkpoint_read_and_replay_checks_passed"]
        for c in after["workflow"]["cohorts"].values()
    )
    failures = sum(
        c["agent_execution"]["failures"] for c in after["workflow"]["cohorts"].values()
    )
    calls = sum(
        c["agent_execution"]["invocations"]
        for c in after["workflow"]["cohorts"].values()
    )
    lines += [
        f"Post-change agent execution failures: **{failures}/{calls}**. Completed-checkpoint read/idempotent-replay checks passed: **{checks}**. Successful-only percentiles use linear interpolation; short failure responses are excluded from successful latency.",
        "These are small warm local samples, not sustained deployed-load or production-p95 measurements. The before run had only two successful sequential samples and one concurrency-two success. Do not claim a speedup from such conditional percentiles. Larger runs can use --cases, --repeats and --concurrency with an appropriate API quota.",
        "## Separate challenge retrieval evaluation",
        "The new challenge uses 24 fresh synthetic questions and 25 shared documents, including 12 lexically overlapping distractors. Some questions require two sources. The corpus is evaluation-only; production knowledge is unchanged. Candidate labels and questions were assistant-authored and still need independent human review.",
        "| Method | Hit Rate@3 | Recall@3 | MRR within top 3 |",
        "|---|---:|---:|---:|",
    ]
    quota = after["workflow"].get("quota_limitation")
    if quota:
        lines[
            lines.index("## Separate challenge retrieval evaluation") : lines.index(
                "## Separate challenge retrieval evaluation"
            )
        ] = [
            "### Workflow validation blocked by daily quota",
            f"A separately recorded interview diagnostic confirmed HTTP 429 on **{quota['bucket']}**: limit {quota['limit_tokens']:,}, used {quota['used_tokens_at_diagnostic']:,}, requested {quota['requested_tokens_at_diagnostic']:,}, Retry-After {quota['retry_after_seconds_at_diagnostic']} seconds. The improved workflow run therefore does not establish better capacity or reliability under an adequate quota. All rejected/failed attempts remain in the table above. Do not attribute the quota-constrained completion rate to JSON-schema accuracy or advertise a production p95 from this run.",
            after.get("post_load_test_changes", ""),
        ]
    summary = challenge["quality"]["summary"]
    for title, key in (
        ("Vector retrieval", "vector_retrieval"),
        ("TF-IDF cosine baseline", "keyword_retrieval"),
    ):
        metrics = summary[key]
        lines.append(
            f"| {title} | {percent(metrics['hit_rate@3'])} | {percent(metrics['recall@3'])} | {metrics['mrr']:.4f} |"
        )
    lines += [
        "These compare two retrieval methods on the same new corpus, not old-versus-new scores on different corpora. No retrieval threshold or prompt was tuned after seeing the challenge results. Out-of-domain questions are kept in a separate diagnostic file; raw top-k retrieval is not an abstention classifier.",
        "## Remaining evaluation work",
        "The challenge has a disjoint 12-profile/35-pair candidate test split and frozen input hashes. Its job labels remain unreviewed and have not been used to retune the matching rubric. A human reviewer should fill human_review_template.csv using the accompanying evidence notes, then record any approved corrections as a new annotation version. Larger sustained runs and deployment cold-start tests remain necessary before claiming production capacity.",
    ]
    output = []
    previous = ""
    for line in lines:
        if output:
            output.append(
                "\n" if previous.startswith("|") and line.startswith("|") else "\n\n"
            )
        output.append(line)
        previous = line
    return "".join(output) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("challenge", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    reports = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in (args.before, args.after, args.challenge)
    ]
    args.output.write_text(compare(*reports), encoding="utf-8")
    print(str(args.output))


if __name__ == "__main__":
    main()

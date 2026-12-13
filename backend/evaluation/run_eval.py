"""Evaluation harness.

python -m evaluation.run_eval                       # everything, both modes
python -m evaluation.run_eval --only retrieval      # embeddings only
python -m evaluation.run_eval --repeats 5 --sleep 4 # gentler on free-tier rate limits
"""

from __future__ import annotations

import argparse
import atexit
import json
import logging
import statistics
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.agents.job_matching_agent import run_job_matching_agent
from app.agents.resume_agent import run_resume_agent
from app.config import settings
from app.models.schemas import JobListing, StudentProfile
from app.rag import vector_store
from app.rag.ingest import ingest_seed_kb
from app.utils import structured

HERE = Path(__file__).parent
DATA = HERE / "data"
RESULTS = HERE / "results"
logger = logging.getLogger("eval")
METRIC_NOTES = (
    "Hit rate and MRR include every query; empty/error results contribute zero. "
    "Retrieval metrics ending in _nonempty exclude empty/error results. "
    "Skill precision and recall are per-attempt macro averages; failed resume "
    "attempts contribute zero. Band accuracy includes failed match attempts as "
    "incorrect. Metrics ending in _successful use completed calls only. "
    "Score consistency uses pairs with at least two successful scores. "
    "Parse failure rates describe output parsing only; resume/match failure "
    "counts also include API, transport, and other execution errors. "
    "Undefined metrics (zero denominator) are null."
)


def _load(name: str) -> Any:
    return json.loads((DATA / name).read_text(encoding="utf-8"))


def band(score: int) -> str:
    return "high" if score >= 70 else "medium" if score >= 40 else "low"


def _norm(s: str) -> str:
    return s.strip().lower()


def _prf(pred: list[str], gold: list[str]) -> tuple[float, float]:
    p, g = {_norm(x) for x in pred}, {_norm(x) for x in gold}
    tp = len(p & g)
    return (tp / len(p) if p else 0.0, tp / len(g) if g else 0.0)


def _ratio(numerator: float, denominator: int) -> float | None:
    return round(numerator / denominator, 3) if denominator else None


def _use_temp_store() -> None:
    """Use a unique pgvector collection without touching application documents."""
    store = vector_store.PGVectorStore(collection=f"eval_{uuid.uuid4().hex}")
    vector_store._store = store
    atexit.register(store.clear)
    ingest_seed_kb()


def eval_retrieval(k: int, sleep: float) -> dict[str, Any]:
    if k < 1:
        raise ValueError("k must be positive")
    cases = _load("retrieval_queries.json")
    hits, empty, rr, misses = 0, 0, [], []
    for c in cases:
        results = vector_store.search(c["query"], k=k, doc_type=c.get("doc_type"))
        time.sleep(sleep)
        # search() also returns [] on errors. Both count as zero overall;
        # a nonempty result is not proof that the retrieval was correct.
        if not results:
            empty += 1
            misses.append({"query": c["query"], "got": []})
            continue
        sources = [d.metadata.get("source") for d, _ in results]
        rank = next(
            (i for i, s in enumerate(sources, 1) if s in c["expected_sources"]), None
        )
        hits += rank is not None
        rr.append(1 / rank if rank else 0.0)
        if rank is None:
            misses.append({"query": c["query"], "got": sources})
    answered = len(cases) - empty
    return {
        "k": k,
        "queries": len(cases),
        "nonempty_results": answered,
        "empty_results": empty,
        "empty_result_rate": _ratio(empty, len(cases)),
        f"hit_rate@{k}": _ratio(hits, len(cases)),
        "mrr": _ratio(sum(rr), len(cases)),
        f"hit_rate@{k}_nonempty": _ratio(hits, answered),
        "mrr_nonempty": _ratio(sum(rr), answered),
        "misses": misses,
    }


def eval_llm(mode: str, repeats: int, sleep: float) -> dict[str, Any]:
    if repeats < 1:
        raise ValueError("repeats must be positive")
    settings.llm_output_mode = mode  # type: ignore[assignment]
    structured.stats.clear()

    resumes = _load("resumes.json")
    labels: dict[str, str] = _load("labels.json")
    jobs = {
        j["id"]: JobListing(**j)
        for j in json.loads(
            (Path(settings.knowledge_base_dir) / "sample_jobs.json").read_text()
        )
    }
    # Matching uses the gold profile so match metrics don't depend on parse noise.
    gold = {
        r["id"]: StudentProfile(
            skills=r["expected_skills"],
            projects=r["projects"],
            experience=r["experience"],
        )
        for r in resumes
    }

    precisions: list[float] = []
    recalls: list[float] = []
    for r in resumes:
        for _ in range(repeats):
            try:
                p = run_resume_agent(r["text"])
                pr, rc = _prf(p.skills, r["expected_skills"])
                precisions.append(pr)
                recalls.append(rc)
            except Exception as exc:  # noqa: BLE001 - every failed attempt counts below
                logger.warning("resume %s failed: %s", r["id"], exc)
            time.sleep(sleep)

    scores: dict[str, list[int]] = {}
    for pair in labels:
        rid, jid = pair.split(":")
        for _ in range(repeats):
            try:
                scores.setdefault(pair, []).append(
                    run_job_matching_agent(gold[rid], jobs[jid]).match_score
                )
            except Exception as exc:  # noqa: BLE001 - includes API and transport failures
                logger.warning("match %s failed: %s", pair, exc)
            time.sleep(sleep)

    multi = [v for v in scores.values() if len(v) > 1]
    flat = [(pair, s) for pair, v in scores.items() for s in v]
    resume_attempts = len(resumes) * repeats
    match_attempts = len(labels) * repeats
    resume_successes = len(precisions)
    match_successes = len(flat)
    correct_bands = sum(band(s) == labels[pair] for pair, s in flat)
    calls = structured.stats["calls"]
    return {
        "mode": mode,
        "llm_calls": structured.stats["calls"],
        "parse_failure_rate_first_attempt": _ratio(
            structured.stats["first_attempt_failures"], calls
        ),
        "parse_failure_rate_final": _ratio(structured.stats["final_failures"], calls),
        "execution_failure_rate_first_attempt": _ratio(
            structured.stats["first_attempt_execution_failures"], calls
        ),
        "execution_failure_rate_final": _ratio(
            structured.stats["final_execution_failures"], calls
        ),
        "retries": structured.stats["retries"],
        "resume_attempts": resume_attempts,
        "resume_successes": resume_successes,
        "resume_failures": resume_attempts - resume_successes,
        "resume_success_rate": _ratio(resume_successes, resume_attempts),
        "skill_precision": _ratio(sum(precisions), resume_attempts),
        "skill_recall": _ratio(sum(recalls), resume_attempts),
        "skill_precision_successful": _ratio(sum(precisions), resume_successes),
        "skill_recall_successful": _ratio(sum(recalls), resume_successes),
        "match_attempts": match_attempts,
        "match_successes": match_successes,
        "match_failures": match_attempts - match_successes,
        "match_success_rate": _ratio(match_successes, match_attempts),
        "pairs_with_multiple_successes": len(multi),
        "score_stdev_mean": round(
            statistics.mean(statistics.pstdev(v) for v in multi), 2
        )
        if multi
        else None,
        "pairs_spread_le_10": round(
            sum(max(v) - min(v) <= 10 for v in multi) / len(multi), 3
        )
        if multi
        else None,
        "band_accuracy": _ratio(correct_bands, match_attempts),
        "band_accuracy_successful": _ratio(correct_bands, match_successes),
    }


def _table(rows: list[dict[str, Any]]) -> str:
    keys = [k for k in rows[0] if k != "mode"]
    lines = [
        "| metric | " + " | ".join(r["mode"] for r in rows) + " |",
        "|---|" + "---|" * len(rows),
    ]
    lines += [f"| {k} | " + " | ".join(str(r[k]) for r in rows) + " |" for k in keys]
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["all", "retrieval", "llm"], default="all")
    ap.add_argument("--modes", nargs="+", default=["legacy", "structured"])
    ap.add_argument("--repeats", type=int, default=3)
    ap.add_argument("--sleep", type=float, default=2.0, help="seconds between calls")
    ap.add_argument("--k", type=int, default=3)
    args = ap.parse_args()

    if settings.llm_provider == "groq" and not settings.groq_api_key:
        print("GROQ_API_KEY is required for the eval harness.")
        return 1

    # if settings.llm_provider == "gemini" and not settings.google_api_key:
    # print("GOOGLE_API_KEY is required for the eval harness.")
    # return 1

    _use_temp_store()
    report: dict[str, Any] = {
        "timestamp": datetime.now(UTC).isoformat(),
        "model": settings.llm_model_name,
        "repeats": args.repeats,
        "metric_notes": METRIC_NOTES,
    }
    md = [
        f"# Eval run {report['timestamp']}\n",
        f"Model: `{settings.llm_model_name}`, repeats: {args.repeats}\n",
        METRIC_NOTES,
    ]

    if args.only in ("all", "retrieval"):
        report["retrieval"] = eval_retrieval(args.k, args.sleep)
        md.append(
            "## Retrieval\n```json\n"
            + json.dumps(report["retrieval"], indent=2)
            + "\n```"
        )

    if args.only in ("all", "llm"):
        rows = [eval_llm(m, args.repeats, args.sleep) for m in args.modes]
        report["llm"] = rows
        md.append("## LLM output\n" + _table(rows))

    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    (RESULTS / f"{stamp}.json").write_text(json.dumps(report, indent=2))
    (RESULTS / "latest.md").write_text("\n\n".join(md))
    print("\n\n".join(md))
    return 0


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s"
    )
    sys.exit(main())

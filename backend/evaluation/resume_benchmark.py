"""Reproducible live measurements for resume claims; never substitutes mocked results.

Run from backend: python -m evaluation.resume_benchmark --phase quality --output PATH
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from app.agents.job_matching_agent import run_job_matching_agent
from app.agents.resume_agent import run_resume_agent
from app.config import settings
from app.models.schemas import JobListing, StudentProfile
from app.rag import vector_store
from app.rag.ingest import seed_if_empty
from app.rag.vector_store import add_document, get_store
from app.utils import structured
from app.utils.llm import get_llm
from evaluation.run_eval import DATA, _prf, band

CLASSES = ("low", "medium", "high")


def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * p
    lo, hi = math.floor(position), math.ceil(position)
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * (position - lo), 4)


def skill_metrics(rows: list[dict]) -> dict:
    count = len(rows)
    return {
        "attempts": count,
        "successes": sum(r["success"] for r in rows),
        "precision": sum(r.get("precision", 0) for r in rows) / count
        if count
        else None,
        "recall": sum(r.get("recall", 0) for r in rows) / count if count else None,
        "f1": sum(r.get("f1", 0) for r in rows) / count if count else None,
    }


def classification_metrics(rows: list[dict]) -> dict:
    matrix = {
        label: {prediction: 0 for prediction in (*CLASSES, "failed")}
        for label in CLASSES
    }
    for row in rows:
        matrix[row["expected"]][row.get("predicted", "failed")] += 1
    per_class = {}
    for label in CLASSES:
        tp = matrix[label][label]
        predicted = sum(matrix[actual][label] for actual in CLASSES)
        support = sum(matrix[label].values())
        precision = tp / predicted if predicted else 0
        recall = tp / support if support else 0
        per_class[label] = {
            "support": support,
            "precision": precision,
            "recall": recall,
            "f1": 2 * precision * recall / (precision + recall)
            if precision + recall
            else 0,
        }
    count = len(rows)
    return {
        "attempts": count,
        "successes": sum(r["success"] for r in rows),
        "accuracy": sum(matrix[label][label] for label in CLASSES) / count
        if count
        else None,
        "macro_f1": statistics.mean(v["f1"] for v in per_class.values())
        if count
        else None,
        "confusion_matrix": matrix,
        "per_class": per_class,
    }


def retrieval_metrics(rows: list[dict], field: str) -> dict:
    hits = recalls = rr = 0.0
    for row in rows:
        sources = row.get(field, [])
        gold = set(row["expected_sources"])
        hits += bool(gold.intersection(sources))
        recalls += len(gold.intersection(sources)) / len(gold) if gold else 0
        rank = next((i for i, source in enumerate(sources, 1) if source in gold), None)
        rr += 1 / rank if rank else 0
    count = len(rows)
    return {
        "queries": count,
        "hit_rate@3": hits / count if count else None,
        "recall@3": recalls / count if count else None,
        "mrr": rr / count if count else None,
        "empty_results": sum(not r.get(field) for r in rows),
    }


def tokens(text: str) -> Counter:
    return Counter(re.findall(r"[a-z0-9]+", text.lower()))


def keyword_search(
    query: str, docs: list[dict], doc_type: str | None, k: int = 3
) -> list[str]:
    """Fixed TF-IDF cosine baseline; same source corpus and type filter as vectors."""
    corpus = [d for d in docs if doc_type is None or d["doc_type"] == doc_type]
    counts = [tokens(d["text"]) for d in corpus]
    document_frequency = Counter(word for counts_ in counts for word in counts_)
    idf = {
        word: math.log((1 + len(corpus)) / (1 + freq)) + 1
        for word, freq in document_frequency.items()
    }

    def weighted(counts_):
        return {
            word: (1 + math.log(freq)) * idf[word]
            for word, freq in counts_.items()
            if word in idf
        }

    q = weighted(tokens(query))
    qnorm = math.sqrt(sum(v * v for v in q.values()))
    ranked = []
    for doc, counts_ in zip(corpus, counts, strict=True):
        vector = weighted(counts_)
        norm = math.sqrt(sum(v * v for v in vector.values()))
        score = (
            sum(value * vector.get(word, 0) for word, value in q.items())
            / (qnorm * norm)
            if qnorm and norm
            else 0
        )
        if score > 0:
            ranked.append((score, doc["source"]))
    return [
        source for _, source in sorted(ranked, key=lambda item: (-item[0], item[1]))[:k]
    ]


class ProviderBudget:
    """Observe real response usage; pace quality calls outside their measured duration."""

    def __init__(self):
        self.remaining = None
        self.reset_at = 0.0
        self.usage = Counter()
        self.http_statuses = Counter()
        if settings.llm_provider == "groq":
            for temperature in (0.1, 0.2, 0.3, 0.5):
                transport = get_llm(temperature).client._client._client
                transport.event_hooks["response"].append(self.observe)

    def observe(self, response):
        self.http_statuses[str(response.status_code)] += 1
        remaining = response.headers.get("x-ratelimit-remaining-tokens")
        if remaining:
            self.remaining = int(remaining)
        reset = response.headers.get("x-ratelimit-reset-tokens", "0s")
        seconds = sum(
            float(value) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600}[unit]
            for value, unit in re.findall(r"([0-9.]+)(ms|s|m|h)", reset)
        )
        self.reset_at = time.monotonic() + seconds
        response.read()
        try:
            usage = response.json().get("usage", {})
            self.usage.update(
                {
                    key: usage.get(key, 0)
                    for key in ("prompt_tokens", "completion_tokens", "total_tokens")
                }
            )
        except (ValueError, TypeError):
            pass

    def wait(self):
        if self.remaining is not None and self.remaining < 3500:
            delay = max(0, self.reset_at - time.monotonic()) + 1
            if delay > 1:
                print(
                    json.dumps(
                        {
                            "event": "quality_rate_limit_pause",
                            "seconds": round(delay, 1),
                        }
                    ),
                    flush=True,
                )
                time.sleep(delay)
            self.remaining = None


def load_data(dataset_dir: Path = DATA) -> tuple[list, dict, dict, list, list]:
    resumes = json.loads((dataset_dir / "resumes.json").read_text(encoding="utf-8"))
    labels = json.loads((dataset_dir / "labels.json").read_text(encoding="utf-8"))
    root = Path(settings.knowledge_base_dir)
    jobs = {
        j["id"]: JobListing(**j)
        for j in json.loads((root / "sample_jobs.json").read_text(encoding="utf-8"))
    }
    queries = json.loads(
        (dataset_dir / "retrieval_queries.json").read_text(encoding="utf-8")
    )
    corpus = dataset_dir / "corpus.json"
    seeds = json.loads(
        (corpus if corpus.exists() else root / "seed_documents.json").read_text(
            encoding="utf-8"
        )
    )
    return resumes, labels, jobs, queries, seeds


def manifest(dataset_dir: Path = DATA) -> dict:
    paths = [
        dataset_dir / (name + ".json")
        for name in ("resumes", "labels", "retrieval_queries")
    ]
    paths += [
        Path(settings.knowledge_base_dir) / name
        for name in ("sample_jobs.json", "seed_documents.json")
    ]
    if (dataset_dir / "corpus.json").exists():
        paths.append(dataset_dir / "corpus.json")
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}


def save(path: Path, report: dict) -> None:
    report["updated_at_utc"] = datetime.now(UTC).isoformat()
    path.parent.mkdir(exist_ok=True, parents=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(report, indent=2), encoding="utf-8")
    temporary.replace(path)


def quality(
    path: Path,
    report: dict,
    delay: float,
    dataset_dir: Path = DATA,
    retrieval_only: bool = False,
) -> None:
    resumes, labels, jobs, queries, seeds = load_data(dataset_dir)
    report.setdefault("quality", {"resumes": [], "matches": [], "retrieval": []})
    data = report["quality"]
    budget = ProviderBudget()
    structured.stats.clear()
    if (dataset_dir / "corpus.json").exists():
        fingerprint = hashlib.sha256(
            (dataset_dir / "corpus.json").read_bytes()
        ).hexdigest()[:16]
        vector_store._store = vector_store.PGVectorStore(
            collection=f"evaluation_{fingerprint}"
        )
        if not get_store().count_shared():
            for document in seeds:
                add_document(
                    document["text"],
                    document["source"],
                    document["doc_type"],
                    stable_ids=True,
                )
        print(
            json.dumps({"event": "evaluation_corpus", "documents": len(seeds)}),
            flush=True,
        )
    else:
        print(json.dumps({"event": "seed", "result": seed_if_empty()}), flush=True)
    store = get_store()
    for case in queries[len(data["retrieval"]) :]:
        row = dict(case)
        started = time.perf_counter()
        try:
            hits = store.similarity_search_with_relevance_scores(
                case["query"], k=3, doc_type=case.get("doc_type")
            )
            row["vector_sources"] = [doc.metadata["source"] for doc, _ in hits]
            row["success"] = True
        except Exception as exc:  # noqa: BLE001 - benchmark records all execution failures
            row.update(success=False, error_type=type(exc).__name__, vector_sources=[])
        row["seconds"] = time.perf_counter() - started
        row["keyword_sources"] = keyword_search(
            case["query"], seeds, case.get("doc_type")
        )
        data["retrieval"].append(row)
        save(path, report)
        print(
            json.dumps(
                {
                    "event": "retrieval",
                    "done": len(data["retrieval"]),
                    "total": len(queries),
                    "success": row["success"],
                }
            ),
            flush=True,
        )
    if retrieval_only:
        data["summary"] = {
            "vector_retrieval": retrieval_metrics(data["retrieval"], "vector_sources"),
            "keyword_retrieval": retrieval_metrics(
                data["retrieval"], "keyword_sources"
            ),
        }
        data["completed_phases"] = ["retrieval"]
        save(path, report)
        print(
            json.dumps({"event": "retrieval_complete", "summary": data["summary"]}),
            flush=True,
        )
        return
    for case in resumes[len(data["resumes"]) :]:
        budget.wait()
        row = {"id": case["id"], "expected_skills": case["expected_skills"]}
        started = time.perf_counter()
        try:
            profile = run_resume_agent(case["text"])
            precision, recall = _prf(profile.skills, case["expected_skills"])
            row.update(
                success=True,
                predicted_skills=profile.skills,
                profile=profile.model_dump(),
                precision=precision,
                recall=recall,
                f1=2 * precision * recall / (precision + recall)
                if precision + recall
                else 0,
            )
        except Exception as exc:  # noqa: BLE001 - benchmark records all execution failures
            row.update(
                success=False,
                error_type=type(exc).__name__,
                http_status=getattr(exc, "status_code", None),
            )
        row["seconds"] = time.perf_counter() - started
        data["resumes"].append(row)
        save(path, report)
        print(
            json.dumps(
                {
                    "event": "resume",
                    "done": len(data["resumes"]),
                    "total": len(resumes),
                    "success": row["success"],
                    "seconds": round(row["seconds"], 2),
                }
            ),
            flush=True,
        )
        time.sleep(delay)
    gold = {
        r["id"]: StudentProfile(
            skills=r["expected_skills"],
            projects=r["projects"],
            experience=r["experience"],
        )
        for r in resumes
    }
    for pair, expected in list(labels.items())[len(data["matches"]) :]:
        budget.wait()
        rid, jid = pair.split(":")
        row = {"pair": pair, "expected": expected}
        started = time.perf_counter()
        try:
            result = run_job_matching_agent(gold[rid], jobs[jid])
            row.update(
                success=True,
                score=result.match_score,
                predicted=band(result.match_score),
            )
        except Exception as exc:  # noqa: BLE001 - benchmark records all execution failures
            row.update(
                success=False,
                error_type=type(exc).__name__,
                http_status=getattr(exc, "status_code", None),
            )
        row["seconds"] = time.perf_counter() - started
        data["matches"].append(row)
        save(path, report)
        print(
            json.dumps(
                {
                    "event": "match",
                    "done": len(data["matches"]),
                    "total": len(labels),
                    "success": row["success"],
                    "seconds": round(row["seconds"], 2),
                }
            ),
            flush=True,
        )
        time.sleep(delay)
    data["summary"] = {
        "skills": skill_metrics(data["resumes"]),
        "job_matching": classification_metrics(data["matches"]),
        "vector_retrieval": retrieval_metrics(data["retrieval"], "vector_sources"),
        "keyword_retrieval": retrieval_metrics(data["retrieval"], "keyword_sources"),
        "structured_output_stats": dict(structured.stats),
        "provider_usage_this_process": dict(budget.usage),
        "provider_http_statuses_this_process": dict(budget.http_statuses),
    }
    data["completed"] = True
    save(path, report)
    print(
        json.dumps({"event": "quality_complete", "summary": data["summary"]}),
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--phase", choices=["quality", "retrieval"], required=True)
    parser.add_argument("--dataset", type=Path, default=DATA)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--delay", type=float, default=2.0)
    args = parser.parse_args()
    report = (
        json.loads(args.output.read_text(encoding="utf-8"))
        if args.output.exists()
        else {
            "started_at_utc": datetime.now(UTC).isoformat(),
            "dataset": str(args.dataset),
            "label_status": "synthetic candidate labels; independent human review pending",
            "corpus_documents": len(load_data(args.dataset)[4]),
            "model": settings.llm_model_name,
            "embedding_model": settings.gemini_embedding_model,
            "manifest_sha256": manifest(args.dataset),
            "structured_output": settings.groq_structured_output,
            "quality_runs_per_case": 1,
            "notes": [
                "Original dataset is regression/development evidence, not an unseen test set.",
                "Quality failures count as zero/incorrect.",
                "Skills use case-insensitive exact string matching and per-resume macro averages.",
                "Job matching uses supplied gold profiles to isolate matching quality.",
                "MRR is evaluated within the top 3 retrieved results.",
                "TF-IDF baseline uses the same shared seed documents and document-type filters.",
            ],
        }
    )
    if (
        report["manifest_sha256"] != manifest(args.dataset)
        or report["model"] != settings.llm_model_name
    ):
        raise ValueError("Dataset/model changed; use a new output file")
    quality(args.output, report, args.delay, args.dataset, args.phase == "retrieval")


if __name__ == "__main__":
    main()

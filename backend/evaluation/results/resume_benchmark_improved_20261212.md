# Pathwise measured resume benchmark — 12 December 2026

Run status: complete.

Live external AI calls with the existing synthetic dataset. Labels are not independently human validated, and the queries are not an independently held-out benchmark. No model prompts or labels were tuned against this run.

Model: `openai/gpt-oss-120b`. Embeddings: `models/gemini-embedding-001`. One attempt per resume/pair, retaining the application's internal retries. Dataset SHA-256 fingerprints and per-case outcomes are in the accompanying JSON.

## Quality results

| Metric | All attempts (failures included) | Successful calls only |
|---|---:|---:|
| Resume skill precision | 98.30% | 98.30% |
| Resume skill recall | 99.54% | 99.54% |
| Resume skill macro-F1 | 98.86% | 98.86% |
| Job-match macro-F1 | 70.60% | 70.60% |
| Job-match band accuracy | 73.17% | 73.17% |

Resume calls completed: **27/27**. Job-match calls completed: **82/82**. Failure types: `{}`.

Skills use case-insensitive exact string matching, macro-averaged over resumes; synonyms are not merged. Missing labels for inferred project skills may penalize precision. A failed parse contributes zero precision, recall and F1. Matching uses gold input profiles to isolate match quality, with bands low <40, medium 40–69, high ≥70. Failed predictions count as false negatives for their true class.

### Confusion matrix

Rows are expected bands; columns are predicted bands. Failed calls remain visible.

| Expected | Low | Medium | High | Failed |
|---|---:|---:|---:|---:|
| low | 34 | 2 | 0 | 0 |
| medium | 11 | 12 | 2 | 0 |
| high | 0 | 7 | 14 | 0 |

## Retrieval and baseline

| Method | Queries | Hit Rate@3 | Recall@3 | MRR within top 3 |
|---|---:|---:|---:|---:|
| Vector retrieval | 13 | 100.00% | 100.00% | 1.0000 |
| TF-IDF cosine keyword baseline | 13 | 100.00% | 100.00% | 1.0000 |

Both methods use the same 13 source documents and document-type filters. Hit Rate@3 counts queries with any relevant source; Recall@3 measures the fraction of all expected sources retrieved. Empty/error retrievals count as zero. These values are not comparable across different corpora or query sets.

## Local workflow performance

local HTTP backend and local Docker PostgreSQL, live external AI APIs.

TXT resume upload/parsing/indexing + create run + all four checkpointed analysis stages; Google login excluded.

batches of 1 or 2 workflows; cooldown between batches is excluded from timings; no application rate limits disabled.

Small synthetic smoke benchmark; no browser, Vercel proxy, Render cold start, or production capacity measurement.

Host: `{'os': 'Windows', 'python': '3.11.0', 'logical_cpus': 12}`.

| Concurrent workflows | Successful/attempted | Success rate | Median successful | p95 successful | p95 all attempts |
|---|---:|---:|---:|---:|---:|
| 1 | 2/6 | 33.33% | 11.96 s | 12.90 s | 12.48 s |
| 2 | 0/6 | 0.00% | undefined | undefined | 1.27 s |

These are warm local HTTP measurements with real network calls to the AI providers. User creation and inter-batch cooldown are excluded. Resume parsing/indexing, HTTP requests, checkpoint writes and all four analysis stages are included. No mocked agent outputs or disabled rate limits were used. Failed workflows were not rerun to replace their results. Percentiles use linear interpolation; these small samples do not establish production p95 or maximum supported concurrency.

### Workflow failure and checkpoint evidence

- Concurrency 1: failed stages `{'interview': 1, 'resume_upload': 2, 'job_analysis': 1}`; final agent execution failures `4/19` (21.05%); checkpoint GET/replay checks passed for 2 completed workflows.

- Concurrency 2: failed stages `{'resume_upload': 5, 'job_analysis': 1}`; final agent execution failures `6/7` (85.71%); checkpoint GET/replay checks passed for 0 completed workflows.

Agent execution failures include provider/API errors after the application's normal retries; they are not equivalent to schema-parser failure rates. Checkpoint GET/replay verifies persisted completion and idempotent replay, not recovery from every possible fault.

## Interpreting these results for a resume

Use the overall scores and state the synthetic sample sizes. Compare retrieval methods only on the same corpus and query set. These local samples do not establish deployed capacity or production p95. Inspect the recorded failure categories before making a reliability claim.

# Pathwise measured resume benchmark — 12 December 2026

Run status: complete.

Live external AI calls with the existing synthetic dataset. Labels are not independently human validated, and the queries are not an independently held-out benchmark. No model prompts or labels were tuned against this run.

Model: `openai/gpt-oss-120b`. Embeddings: `models/gemini-embedding-001`. One attempt per resume/pair, retaining the application's internal retries. Dataset SHA-256 fingerprints and per-case outcomes are in the accompanying JSON.

## Quality results

| Metric | All attempts (failures included) | Successful calls only |
|---|---:|---:|
| Resume skill precision | 32.18% | 96.54% |
| Resume skill recall | 33.33% | 100.00% |
| Resume skill macro-F1 | 32.70% | 98.11% |
| Job-match macro-F1 | 56.61% | 57.70% |
| Job-match band accuracy | 56.10% | 58.97% |

Resume calls completed: **9/27**. Job-match calls completed: **78/82**. Failure types: `{'BadRequestError': 22}`.

Skills use case-insensitive exact string matching, macro-averaged over resumes; synonyms are not merged. Missing labels for inferred project skills may penalize precision. A failed parse contributes zero precision, recall and F1. Matching uses gold input profiles to isolate match quality, with bands low <40, medium 40–69, high ≥70. Failed predictions count as false negatives for their true class.

### Confusion matrix

Rows are expected bands; columns are predicted bands. Failed calls remain visible.

| Expected | Low | Medium | High | Failed |
|---|---:|---:|---:|---:|
| low | 17 | 17 | 1 | 1 |
| medium | 0 | 8 | 14 | 3 |
| high | 0 | 0 | 21 | 0 |

## Retrieval and baseline

| Method | Queries | Hit Rate@3 | Recall@3 | MRR within top 3 |
|---|---:|---:|---:|---:|
| Vector retrieval | 13 | 100.00% | 100.00% | 1.0000 |
| TF-IDF cosine keyword baseline | 13 | 100.00% | 100.00% | 1.0000 |

Hit Rate@3 difference: **0.00 percentage points**. Both methods use the same 13 shared source documents and document-type filters; the source documents each fit in one chunk. Each query currently has one relevant source, so Recall@3 equals Hit Rate@3 on this dataset. Empty/error retrievals count as zero.

## Local workflow performance

local HTTP backend and local Docker PostgreSQL, live external AI APIs.

TXT resume upload/parsing/indexing + create run + all four checkpointed analysis stages; Google login excluded.

batches of 1 or 2 workflows; cooldown between batches is excluded from timings; no application rate limits disabled.

Small synthetic smoke benchmark; no browser, Vercel proxy, Render cold start, or production capacity measurement.

Host: `{'os': 'Windows', 'python': '3.11.0', 'logical_cpus': 12}`.

| Concurrent workflows | Successful/attempted | Success rate | Median successful | p95 successful | p95 all attempts |
|---|---:|---:|---:|---:|---:|
| 1 | 2/6 | 33.33% | 10.88 s | 10.88 s | 10.88 s |
| 2 | 1/6 | 16.67% | 11.45 s | 11.45 s | 8.93 s |

These are warm local HTTP measurements with real network calls to the AI providers. User creation and inter-batch cooldown are excluded. Resume parsing/indexing, HTTP requests, checkpoint writes and all four analysis stages are included. No mocked agent outputs or disabled rate limits were used. Failed workflows were not rerun to replace their results. Percentiles use linear interpolation; these small samples do not establish production p95 or maximum supported concurrency.

### Workflow failure and checkpoint evidence

- Concurrency 1: failed stages `{'resume_upload': 4}`; final agent execution failures `4/14` (28.57%); checkpoint GET/replay checks passed for 2 completed workflows.

- Concurrency 2: failed stages `{'resume_upload': 5}`; final agent execution failures `5/10` (50.00%); checkpoint GET/replay checks passed for 1 completed workflows.

Agent execution failures include provider/API errors after the application's normal retries; they are not equivalent to schema-parser failure rates. Checkpoint GET/replay verifies persisted completion and idempotent replay, not recovery from every possible fault.

## Interpreting these results for a resume

Use the overall scores and state the synthetic sample sizes. Do not claim an improvement over keyword search when Hit Rate@3 is tied. Do not describe these local measurements as a Vercel/Render load test. The observed provider failures should be addressed and evaluated in a separate, clearly identified run before making a high-reliability claim.

## Separate diagnostic (excluded from scores)

The scored outcomes above were not replaced by diagnostic calls. A later synthetic resume call reproduced this provider response:

```json
[
  {
    "id": "security_student",
    "success": false,
    "type": "BadRequestError",
    "http_status": 400,
    "provider_code": "tool_use_failed",
    "message": "Tool call validation failed: tool call validation failed: attempted to call tool 'json' which was not in request.tools"
  }
]
```

This confirms an invalid tool-call failure in the current structured-output path. It does not establish that every HTTP 400 had exactly the same cause. Fix and validate that path before rerunning a separately identified benchmark.

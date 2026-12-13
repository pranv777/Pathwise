# Pathwise improvement validation

## Changes

Native strict JSON Schema replaces Groq function calling for structured output. Pydantic validates the returned JSON. Provider errors, output errors and final execution failures are counted separately. Retries are bounded and honor Retry-After; permanent request/auth errors and refusals are not retried. The SDK does not add another retry budget.

Job matching now uses explicit requirements, project evidence, experience and bonus weights, with limits for missing core capabilities. Shared query embeddings use a bounded in-memory cache; result sets still read PostgreSQL on every call and private queries bypass the cache.

## Same-input regression comparison

Model: `openai/gpt-oss-120b`. Dataset SHA-256 fingerprints match exactly. Both runs use 27 synthetic resumes, 82 labeled pairs and 13 retrieval queries. This original dataset has informed development and is not an unseen holdout. Failed calls remain in denominators.

| Metric | Before | After |
|---|---:|---:|
| Resume skill precision | 32.18% | 98.30% |
| Resume skill recall | 33.33% | 99.54% |
| Resume skill f1 | 32.70% | 98.86% |
| Resume calls completed | 9/27 | 27/27 |
| Job-match macro_f1 | 56.61% | 70.60% |
| Job-match accuracy | 56.10% | 73.17% |
| Job-match calls completed | 78/82 | 82/82 |

## Real local HTTP workflow measurements

The timer includes TXT upload, resume extraction/indexing, creation of a preparation run, and all four checkpointed analysis stages. Authentication is exercised with synthetic-user JWTs; Google login is excluded. Real AI API calls and normal application rate limits are used. Inter-batch cooldown and user creation are outside the timer.

| Concurrency | Before completion | After completion | Before successful median / p95 | After successful median / p95 |
|---|---:|---:|---:|---:|
| 1 | 2/6 (33.33%) | 2/6 (33.33%) | 10.88 s / 10.88 s | 11.96 s / 12.90 s |
| 2 | 1/6 (16.67%) | 0/6 (0.00%) | 11.45 s / 11.45 s | undefined / undefined |

Post-change agent execution failures: **10/26**. Completed-checkpoint read/idempotent-replay checks passed: **2**. Successful-only percentiles use linear interpolation; short failure responses are excluded from successful latency.

These are small warm local samples, not sustained deployed-load or production-p95 measurements. The before run had only two successful sequential samples and one concurrency-two success. Do not claim a speedup from such conditional percentiles. Larger runs can use --cases, --repeats and --concurrency with an appropriate API quota.

### Workflow validation blocked by daily quota

A separately recorded interview diagnostic confirmed HTTP 429 on **tokens per day**: limit 200,000, used 199,087, requested 1,908, Retry-After 430 seconds. The improved workflow run therefore does not establish better capacity or reliability under an adequate quota. All rejected/failed attempts remain in the table above. Do not attribute the quota-constrained completion rate to JSON-schema accuracy or advertise a production p95 from this run.

HTTP429/Retry-After upload mapping and friendly quota messages were added after this load run and are covered by mocked route/UI tests. Recorded load HTTP statuses remain unchanged.

## Separate challenge retrieval evaluation

The new challenge uses 24 fresh synthetic questions and 25 shared documents, including 12 lexically overlapping distractors. Some questions require two sources. The corpus is evaluation-only; production knowledge is unchanged. Candidate labels and questions were assistant-authored and still need independent human review.

| Method | Hit Rate@3 | Recall@3 | MRR within top 3 |
|---|---:|---:|---:|
| Vector retrieval | 100.00% | 97.92% | 1.0000 |
| TF-IDF cosine baseline | 95.83% | 85.42% | 0.8194 |

These compare two retrieval methods on the same new corpus, not old-versus-new scores on different corpora. No retrieval threshold or prompt was tuned after seeing the challenge results. Out-of-domain questions are kept in a separate diagnostic file; raw top-k retrieval is not an abstention classifier.

## Remaining evaluation work

The challenge has a disjoint 12-profile/35-pair candidate test split and frozen input hashes. Its job labels remain unreviewed and have not been used to retune the matching rubric. A human reviewer should fill human_review_template.csv using the accompanying evidence notes, then record any approved corrections as a new annotation version. Larger sustained runs and deployment cold-start tests remain necessary before claiming production capacity.

# Quota-failed workflow retries — 13 December 2026

Only scenarios that failed with confirmed provider rate-limit errors were selected. The original two successful scenarios and all quality evaluations were skipped. The old temporary database was removed, so each selected scenario restarted end to end; this was not continuation from its old checkpoint.

Model: `openai/gpt-oss-120b`. Original dataset fingerprints matched. Environment: local HTTP backend, isolated local PostgreSQL/pgvector, real external AI APIs. Host: `{'os': 'Windows', 'python': '3.11.0', 'logical_cpus': 12}`.

Inter-batch cooldown: 60.0 seconds, excluded from timing. Application rate limits and bounded retries were unchanged. Resume upload/parsing/indexing, creation and all four analysis stages were timed. Google login, test-user creation and server startup were excluded.

## New retry attempts only

| Concurrent workflows | Successful / attempted | Success rate | Median successful | p95 successful | p95 all attempts | Checkpoint read/replay passed |
|---|---:|---:|---:|---:|---:|---:|
| 1 | 4/4 | 100.00% | 11.23 s | 11.74 s | 11.74 s | 4 |
| 2 | 3/6 | 50.00% | 10.97 s | 12.75 s | 16.18 s | 3 |

## Historical accounting

Original run: 2/12 completed, with 10 quota failures. New retry pass: 7/10 completed. Across both sessions: 9/22 successful attempts; no original failure was removed or replaced.

Distinct scenarios completed before the separate checkpoint recovery: 9/12. Eventual coverage is not a first-attempt reliability rate. The two old successful cases are retained but were not rerun, and their durations are not pooled into the new retry-only percentiles.

## Limits of this measurement

These small, selected synthetic samples measure local warm-backend behavior after quota recovery. They do not establish maximum supported concurrency, sustained deployed capacity, or production p95. Percentiles use linear interpolation over successful retries only; raw durations and failures remain in the JSON.

Run status: complete. Remaining selected scenarios: 0.

## Separate checkpoint recovery

These follow-up recovery calls were sequential after cooldown and are not replacements for the concurrency-test outcomes. Recovery times include only the remaining stages, not the original end-to-end workflow.

| Case | Steps already saved | Recovered | Remaining-stage time | Completed stages not rerun |
|---|---:|---:|---:|---:|
| fullstack_react | 2 | True | 9.50 s | True |
| ml_student | 2 | True | 7.65 s | True |
| java_backend | 2 | True | 6.37 s | True |

Selected scenarios completed after recovery: 10/10. Including the two old successes: 12/12 original scenarios eventually completed. This eventual coverage does not change the initial retry pass's measured success rate or p95.

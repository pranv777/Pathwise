# Larger local workflow benchmark — 13 December 2026

**Run finished early on Groq daily quota: 26 attempted, 25 completed, 1 failed, 4 of the planned 30 unattempted.** All attempted cases remain in the evidence; none were replaced or discarded.

| Metric | Result |
|---|---:|
| Observed end-to-end success rate | 25/26 (96.15%) |
| Final workflow failure rate | 1/26 (3.85%) |
| Median latency, all attempts | 35.71 seconds |
| p95 latency, all attempts | 40.63 seconds |
| Median latency, completed workflows | 35.68 seconds |
| p95 latency, completed workflows | 39.23 seconds |
| Slowest completed workflow | 41.04 seconds |
| Longest attempt (quota-blocked failure) | 118.31 seconds |
| Completed within 20 seconds | 2/26 (7.69%) |
| Completed checkpoint read/replay checks passed | 25/25 |
| Distinct synthetic resumes attempted | 24 |
| Reported Groq tokens | 118,622 (70,292 input + 48,330 output) |

## Interpretation

The run exercised one active workflow at a time with no cooldown between cases. 25 of 26 attempts experienced scheduled waiting. Waiting contributed 669 of 955.85 measured seconds (70.0%) and is included in the reported end-to-end latencies.

Groq returned one HTTP 429 identified as a daily token/request quota limit. The numeric observer recorded the daily-limit flag without retaining the provider's private error message. Attempt 26 (django_dev) parsed and indexed the resume, then could not execute job analysis within the allowed retry window. It waited 116 seconds and failed after 118.31 seconds when its next retry would extend beyond the 180-second attempt deadline. It completed no analysis stages. The driver then stopped before attempting the four remaining scheduled cases.

The local database independently contained 25 completed runs and one failed run, with 13 shared knowledge-base chunks. There were 126 successful logical agent invocations and no recorded final agent exceptions. Logical agent counts are distinct from model requests because some stages can complete without calling the model. Provider telemetry recorded 123 successful model responses and one 429; quota deferrals are not counted as model-output failures.

## Comparison with the earlier 11.74-second local result

The earlier result came from four successful sequential retry workflows with a 60-second inter-batch cooldown excluded from their timings. This new run uses current quota-aware code and back-to-back arrivals with no cooldown. The model and synthetic inputs are live, and the input mix and code have also changed. The difference is not a controlled estimate of application regression or an effect of sample size alone.

The larger sample does not reproduce 11.74 seconds under sustained sequential use. For claims about this workload, use the new results and retain the quota failure in the success-rate denominator.

## Protocol and limits

- Environment: Local Windows HTTP backend and isolated Docker PostgreSQL; live external Groq and Google embedding APIs. Python 3.11.0, 12 logical CPUs.
- Model: openai/gpt-oss-120b; embeddings: models/gemini-embedding-001. Local application source commit: a4e0b414bec9541cb9a079756d068596463031ec. The evaluation-only instrumentation was added locally for this run.
- Timed path: TXT resume upload, parsing and indexing, workflow creation, job analysis, skill-gap detection, roadmap generation, and interview preparation. HTTP overhead and in-workflow waits/retries are included.
- Server startup, knowledge-base seeding, Google sign-in, local test-account creation, and checkpoint verification requests are excluded. This is a warm local API benchmark, not browser rendering, production performance, or a cold-start test.
- Quota admission remained enabled at the configured 8,000 tokens/minute and 200,000 tokens/day; SDK/application retries and output validation stayed enabled. External requests sharing the Groq organization are outside this isolated database ledger.
- Fixed schedule: all 27 synthetic regression resumes plus three repeats, shuffled with seed 42. Only the first 26 scheduled attempts ran, covering 24 distinct resumes. Labels have not been independently human reviewed; correctness, skill F1, retrieval quality, and groundedness were not rescored.
- Planned stop rules were an observed daily quota, a 140,000-token start threshold checked between workflows, or three consecutive failures. The observed daily quota stopped this run first, at 118,622 reported tokens; this is not the account's total daily usage.
- p95 uses linear interpolation. The 26-attempt and 25-success samples are more informative than four runs but still provide a provisional tail estimate from one session. Unattempted cases are not treated as successes or failures, and no success rate under multiple concurrent users is established.
- Token usage comes from real provider responses. It excludes Google embedding usage; monetary cost was not estimated.

## Per-attempt evidence

| Attempt | Synthetic resume | Success | Seconds | Scheduled wait seconds | Groq tokens |
|---|---|---|---:|---:|---:|
| 1 | ml_ops | Yes | 11.25 | 0 | 4,865 |
| 2 | pentester | Yes | 15.73 | 4 | 4,842 |
| 3 | nlp_researcher | Yes | 36.35 | 22 | 4,920 |
| 4 | sde_generalist | Yes | 33.76 | 23 | 4,494 |
| 5 | golang_backend | Yes | 35.74 | 22 | 4,753 |
| 6 | frontend_react | Yes | 36.91 | 19 | 5,130 |
| 7 | dsa_cp | Yes | 37.30 | 28 | 4,687 |
| 8 | devops_student | Yes | 39.40 | 26 | 5,326 |
| 9 | data_analyst | Yes | 34.28 | 24 | 4,596 |
| 10 | network_eng | Yes | 38.55 | 22 | 5,113 |
| 11 | llm_app | Yes | 34.89 | 25 | 4,735 |
| 12 | cyber_python | Yes | 35.79 | 25 | 4,813 |
| 13 | ml_student | Yes | 28.10 | 21 | 3,753 |
| 14 | db_specialist | Yes | 35.68 | 27 | 4,771 |
| 15 | android_dev | Yes | 35.10 | 24 | 4,655 |
| 16 | backend_py | Yes | 36.74 | 28 | 4,861 |
| 17 | fullstack_react | Yes | 36.20 | 23 | 4,803 |
| 18 | soc_analyst | Yes | 35.21 | 26 | 4,766 |
| 19 | fullstack_python | Yes | 28.90 | 21 | 3,738 |
| 20 | ml_student | Yes | 25.91 | 19 | 3,743 |
| 21 | cs_fresher_minimal | Yes | 38.23 | 28 | 4,660 |
| 22 | fullstack_react | Yes | 35.32 | 22 | 4,872 |
| 23 | java_backend | Yes | 35.32 | 23 | 4,849 |
| 24 | web_basic | Yes | 41.04 | 27 | 5,198 |
| 25 | mern_dev | Yes | 35.83 | 24 | 4,865 |
| 26 | django_dev | No | 118.31 | 116 | 814 |

Unattempted, in schedule order: ds_student, backend_py, security_student, vector_db_dev.

## Reproduction

Use an isolated local pgvector/PostgreSQL database, install the project requirements, and apply migrations first. The existing .env supplies API keys; never place secrets in reports. From backend:

```powershell
python -m evaluation.local_capacity_benchmark --attempts 30 --port 18766 --token-budget 140000 --deadline-seconds 180 --output evaluation/results/NEW_RESULT_FILENAME.json
```

Use a fresh result filename. Quota availability, provider/model behavior, caching, and network conditions can change results. The previous raw run must remain intact.

Raw evidence: `local_workflow_30_20261213.json` (retained locally; JSON output is ignored by the repository's existing Git rules). Evaluation utility checks: 27 tests passed, including numeric usage accounting and minute/day quota classification.

# Pathwise deployed workflow pilot — 13 December 2026

Completed live through https://pathwise-omega-orcin.vercel.app, forwarding to the Singapore Render backend https://pathwise-9pzo.onrender.com. One dedicated test account, one active workflow at a time, six distinct synthetic resumes. All six planned attempts are retained.

| Metric | Measured result |
|---|---:|
| End-to-end workflow completion within 180 seconds | 6/6 (100%) |
| Final workflow failure rate | 0.00% |
| Median end-to-end latency | 30.28 seconds |
| Provisional p95 end-to-end latency | 35.54 seconds |
| Successful within 20 seconds | 2/6 (33.33%) |
| Saved-checkpoint read/replay checks passed | 6/6 |

## Individual attempts

| Synthetic resume | Completed | End-to-end seconds | Scheduled wait seconds | Checkpoint verified |
|---|---|---:|---:|---|
| backend_py | Yes | 17.41 | 0 | Yes |
| fullstack_react | Yes | 12.07 | 0 | Yes |
| ml_student | Yes | 26.86 | 12 | Yes |
| security_student | Yes | 33.69 | 18 | Yes |
| java_backend | Yes | 36.08 | 20 | Yes |
| dsa_cp | Yes | 33.90 | 23 | Yes |

## Interpretation

Completion and checkpoint consistency were good in this pilot. The 20-second latency target was missed by four of six workflows. Those four experienced scheduled quota-admission waits of 12, 18, 20, and 23 seconds.
Scheduled waiting contributed 73 seconds across 160.02 total workflow seconds (45.6%). Waiting stays included in every reported end-to-end latency. This run does not establish the maximum throughput or exact remaining provider quota.

## Protocol and limits

- Timings include TXT upload, resume parsing/indexing, workflow creation, job analysis, skill-gap analysis, learning roadmap, interview preparation, HTTP overhead, and scheduled retry/admission waits.
- All six workflows completed all four saved analysis stages. Completion does not establish factual correctness, groundedness, or skill/matching accuracy.
- Google login, browser rendering, and follow-up checkpoint read/replay checks are outside the timed workflow.
- Health/authentication/schema checks preceded the pilot, so these results do not measure a cold start. Initial setup authentication checks failed because the saved cookie included its name and quotes; these were resolved before any timed workflow or model call.
- Closed-loop sequential requests, with no cooldown between cases. The 180-second limit includes scheduled waits. p95 uses linear interpolation and is provisional with only six observations.
- Six existing synthetic regression resumes were used; labels have not been independently human-reviewed. Skill extraction, job matching, retrieval, and human-rated answer quality were not rescored here.
- Only one test-account credential was supplied. Concurrency 2 and 5, sustained multi-user capacity, token usage, and cost remain unmeasured.
- The operator confirmed the updated deployment, and the live OpenAPI schema included retry/deadline fields. Local commit a4e0b414bec9541cb9a079756d068596463031ec was recorded; the server does not independently expose its deployed commit.

Raw evidence: `deployed_workflow_pilot_20261213_120656.json` (locally retained JSON; ignored by the existing Git rules). No credentials are stored in this report or the raw results.

# Routing and checkpoint-token evaluation — 13 December 2026

**Status: partial and quota blocked. No full routing score or checkpoint token-savings percentage has been established.**

| Measurement | Observed result | Coverage |
|---|---|---|
| Routing macro-F1 | 100% on six scored requests, diagnostic only | 6/120 requests; one per route |
| Routing accuracy | 6/6 correct, diagnostic only | Six synthetic requests |
| Checkpoint recovery token reduction | Not measured | 0/6 complete paired comparisons |

## Routing

The production ROUTER_SYSTEM_PROMPT, RouteOut schema, invoke_json validation, invalid-route fallback, and temperature 0.1 were used unchanged with live openai/gpt-oss-120b calls. No downstream MCP tools or agents were executed. The frozen synthetic benchmark contains 20 examples per route: 12 direct, four contrasting/negated-intent requests, and four conversation-dependent follow-ups.

The first six scheduled requests were classified correctly, one from each route. They consumed 3,734 reported Groq tokens (3,254 prompt and 480 completion tokens). All six provider responses were HTTP 200. Case seven was deferred by the retained quota-admission ledger for 190 seconds, exceeding the 20-second wait bound for this pass; it was not scored as an incorrect model prediction. The prior live benchmark had already observed the provider daily limit. This routing pass itself did not make another upstream 429 request.

The six-case 100% score is not a defensible resume result for the full 120-case benchmark. There is only one scored example per class. The assistant-authored labels remain pending independent human review. Human review columns are provided in evaluation/data/routing_v1/human_review_template.csv. No prompts or labels were tuned against observed predictions.

| Case | Expected | Predicted |
|---|---|---|
| rag_answer-10 | rag_answer | rag_answer |
| skill_gap-10 | skill_gap | skill_gap |
| job_search-20 | job_search | job_search |
| learning-11 | learning | learning |
| interview-13 | interview | interview |
| github_analysis-15 | github_analysis | github_analysis |

## Checkpoint token savings

The prepared experiment uses six paired comparisons: the first two fixed synthetic profiles, each interrupted after one, two, and three completed analysis stages. The checkpoint arm reopens a new LangGraph/saver from PostgreSQL and generates the remaining stages. The restart arm creates a new run and executes all four analysis stages from the same profile and job. Resume extraction and indexing are excluded from both arms. Execution order is alternated. No generated model responses are mocked.

Recovery-only reduction is 1 - continuation_tokens / full_restart_tokens. A separate comparison includes initial prefix generation in both arms. Aggregation uses token totals over complete pairs, not an unweighted average of percentages. The experiment records agent executions to check that completed stages are not repeated. The interruption is a controlled stop at a saved stage boundary, not a real provider failure or a killed operating-system process.

The first prefix-generation phase was blocked by quota admission before any Groq generation. It used zero reported Groq tokens and completed no pair. Zero tokens here does not establish savings: no complete continuation or restart baseline exists. No checkpoint token-reduction percentage is reported.

## Resume after quota is available

The dedicated local database and partial reports are retained. Do not delete or replace the original results. Start the stopped container and read its current host port:

```powershell
docker start pathwise-local-p95-20261213
docker port pathwise-local-p95-20261213 5432/tcp
```

From backend, set DATABASE_URL to the isolated database using that port, then resume:

```powershell
$env:DATABASE_URL="postgresql+psycopg://pathwise:pathwise_eval@127.0.0.1:<PORT>/pathwise_eval"
python -m evaluation.routing_benchmark --resume --output evaluation/results/routing_benchmark_20261213.json --max-wait-seconds 60
python -m evaluation.checkpoint_token_benchmark --resume --output evaluation/results/checkpoint_token_benchmark_20261213.json --max-wait-seconds 60
```

The routing runner preserves existing predictions and skips scored cases; blocked attempts remain in its history. The checkpoint runner preserves generated stages and partial phase token counts. Available provider quota is still required. It cannot be increased by creating a fresh database or using a local endpoint.

## Validation and raw evidence

- Evaluation test suite: 31 passed, including routing class balance/hash checks, failed-call macro-F1 accounting, token-savings denominators, and weighted aggregation that excludes unfinished comparisons.
- Raw evidence: routing_benchmark_20261213.json and checkpoint_token_benchmark_20261213.json, retained locally and ignored by the existing result-JSON rules.
- Dataset: evaluation/data/routing_v1; its manifest was frozen before model calls. Application routing prompts, model selection, and workflow logic were not changed.

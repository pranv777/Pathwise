# Pathwise measured resume benchmark — 12 December 2026

Run status: retrieval complete; resume, matching and workflow measurements not run.

Live external AI calls with the existing synthetic dataset. Labels are not independently human validated, and the queries are not an independently held-out benchmark. No model prompts or labels were tuned against this run.

Model: `openai/gpt-oss-120b`. Embeddings: `models/gemini-embedding-001`. One attempt per resume/pair, retaining the application's internal retries. Dataset SHA-256 fingerprints and per-case outcomes are in the accompanying JSON.

## Quality results

| Metric | All attempts (failures included) | Successful calls only |
|---|---:|---:|
| Resume skill precision | undefined | undefined |
| Resume skill recall | undefined | undefined |
| Resume skill macro-F1 | undefined | undefined |
| Job-match macro-F1 | undefined | undefined |
| Job-match band accuracy | undefined | undefined |

Resume calls completed: **0/0**. Job-match calls completed: **0/0**. Failure types: `{}`.

Skills use case-insensitive exact string matching, macro-averaged over resumes; synonyms are not merged. Missing labels for inferred project skills may penalize precision. A failed parse contributes zero precision, recall and F1. Matching uses gold input profiles to isolate match quality, with bands low <40, medium 40–69, high ≥70. Failed predictions count as false negatives for their true class.

### Confusion matrix

Rows are expected bands; columns are predicted bands. Failed calls remain visible.

| Expected | Low | Medium | High | Failed |
|---|---:|---:|---:|---:|
| low | 0 | 0 | 0 | 0 |
| medium | 0 | 0 | 0 | 0 |
| high | 0 | 0 | 0 | 0 |

## Retrieval and baseline

| Method | Queries | Hit Rate@3 | Recall@3 | MRR within top 3 |
|---|---:|---:|---:|---:|
| Vector retrieval | 24 | 100.00% | 97.92% | 1.0000 |
| TF-IDF cosine keyword baseline | 24 | 95.83% | 85.42% | 0.8194 |

Both methods use the same 25 source documents and document-type filters. Hit Rate@3 counts queries with any relevant source; Recall@3 measures the fraction of all expected sources retrieved. Empty/error retrievals count as zero. These values are not comparable across different corpora or query sets.

## Interpreting these results for a resume

Use the overall scores and state the synthetic sample sizes. Do not claim an improvement over keyword search when Hit Rate@3 is tied. Do not describe these local measurements as a Vercel/Render load test. The observed provider failures should be addressed and evaluated in a separate, clearly identified run before making a high-reliability claim.

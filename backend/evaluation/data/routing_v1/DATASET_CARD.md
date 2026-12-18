# Routing benchmark v1

120 synthetic requests, 20 for each production route: job_search,
github_analysis, skill_gap, learning, interview, rag_answer. Each class contains
12 direct requests, four requests with distracting/negated intents, and four
conversation-dependent follow-ups. Examples and labels were authored by the
assistant before running the benchmark; independent human review is pending.

The label identifies the single primary requested action under the existing
router's six-route contract. General informational questions about a topic do not
request the corresponding tool. Historical dialogue is input, not another test
prediction. No real messages, resumes, or private GitHub accounts are included.

The test invokes the production router prompt, schema, temperature, validation,
and fallback rule. It evaluates route selection, not downstream tool success,
argument extraction, answer quality, or full-chat task completion. Model prompts
and labels must not be tuned against this run. A canonical LF-byte SHA-256 is
recorded before calls; completed cases and quota-blocked attempts are retained.

Do not present a partial, quota-blocked run as the full 120-request benchmark.
Candidate labels should be independently reviewed before stronger quality claims.

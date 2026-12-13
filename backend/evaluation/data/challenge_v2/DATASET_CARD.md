# Challenge dataset v2

The original 27 resumes and 82 match labels are development/regression data because
their results have already informed implementation changes. Their contents are
preserved. The new test split contains 12 different synthetic profiles, 35 labeled
pairs, and 24 fresh retrieval queries. Input hashes are frozen in split_manifest.json.
SHA-256 hashes use file bytes with CRLF line endings normalized to LF, so Windows
and Linux checkouts produce the same fingerprint. Other byte changes, including
JSON formatting changes, still invalidate a frozen hash. The manifest's original
Windows byte hashes were converted to this format without changing dataset content.
No resume identity occurs in both splits. Do not tune prompts or thresholds on test.

The shared retrieval corpus has 25 source documents: the original 13 plus 12
lexically overlapping distractors. Several test questions need multiple sources,
so Recall@3 now measures something different from Hit Rate@3. Corpus extensions
are evaluation-only and are not added to production knowledge.

All new profiles, queries and candidate labels were authored by the assistant.
They are not real-user data or independently human-validated ground truth. A human
reviewer should inspect label_notes.json and check that expected_skills includes
explicit and implied skills before approving resume claims. Record disagreements
and reviewer identity/date in a new annotation version; do not silently overwrite
this frozen candidate benchmark. Human review has not been performed by this run.

Unsupported questions are recorded separately for abstention diagnostics. They
are not silently included as failures in answerable-query ranking metrics. The
application's raw top-k retrieval always returns nearest candidates, so it must
not be described as an abstention classifier.

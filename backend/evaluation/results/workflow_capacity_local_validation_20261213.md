# Workflow capacity changes: local validation, 13 December 2026

Status: implemented locally; **not pushed, deployed, or production load tested**.
No new workflow success-rate or latency claim is established by this validation.

Changes:

- PostgreSQL admission coordinates estimated Groq token/request budgets across
  workers, refunds unused token reservations using reported usage, and persists
  provider cooldowns. It cannot raise the organization's provider quota.
- Workflows save a waiting time and continue from their checkpoint through the
  active browser, with a bounded attempt deadline. Permanent failures stop;
  explicit manual resume preserves completed stages and opens a new time window.
- Model prompts, retrieved context, and output budgets are bounded. Truncated
  structured responses retry with a larger output allowance. Prior quality
  measurements apply to the earlier prompt version until rerun.
- The deployed load runner includes waits and failures, reports the 20-second
  success SLO separately, uses dedicated account tokens, and preserves each attempt.

Validation:

- Full backend suite: **379 passed**, including PostgreSQL coordination,
  checkpoint recovery, retry deadlines, and migration upgrade/check/downgrade.
- Additional load-runner tests: **5 passed** using simulated HTTP responses
  and a controlled clock. These are correctness tests, not measured throughput.
- Full frontend suite: **252 passed** across 36 files.
- Backend Ruff and mypy passed; frontend ESLint, type checking, and production
  build passed. Changed frontend files were formatted.
- Repository-wide frontend formatting check reports pre-existing differences
  in 25 untouched files; the combined `npm run check` stops at that step.

Next: push the reviewed code, verify both deployments use the new commit and
the backend migration succeeds, then run a small deployed pilot through the
Vercel URL. Use fresh result files and count all attempts, including quota and
deadline failures. Increase samples only within the available quota budget.

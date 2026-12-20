# Pathwise

![CI](https://github.com/pranavh-57/Placement-and-Career-Assistant/actions/workflows/ci.yml/badge.svg)

An AI assistant that helps college students prepare for placements. Upload a
resume, find jobs and campus drives, see how well you match, learn what skills
you're missing, and practise for the interview. It is built from cooperating
AI agents, a retrieval (RAG) knowledge base and real MCP tool servers.

## Features

- **Resume analysis** — upload a PDF, DOCX or TXT resume; skills, education,
  projects and experience are extracted into an editable, saved profile.
- **Job search** — live web search (or a built-in fallback list) with an
  internship / full-time filter.
- **Match score and skill gaps** — a 0–100 match against any job, with matched
  and missing skills ranked by priority.
- **Learning roadmap** — a study plan for your missing skills, grounded in a
  curated knowledge base so it recommends real resources.
- **Interview prep** — role-specific questions with model answers.
- **Saved preparation workflow** — LangGraph runs job analysis, skill-gap analysis,
  a learning roadmap and interview questions as individually checkpointed stages.
  Resume a saved plan from the dashboard or History after a failed request or refresh.
- **Application tracker** — save jobs and move them through Saved, Applied,
  Interview, Offer and Rejected, with notes.
- **Placement calendar** — upcoming campus drives filtered by branch, CGPA,
  type and location, with eligibility checks and calendar export (.ics).
- **GitHub profile card** — turns your public repos into skill evidence.
- **AI chat assistant** — free-form questions routed to the right agent or tool.
- **Accounts and privacy** — Google sign-in, per-user data, and a one-click "Delete my data".

## How it works

```
React (Vite)  ──►  FastAPI  ──►  Agents (LangChain + Groq)
                      │                │
                      │                ├──►  RAG: PostgreSQL/pgvector store (Gemini embeddings)
                      │                └──►  MCP tools: job search, GitHub
                      └──►  PostgreSQL (users, history, saved jobs)
```

- **Six agents:** resume, job matching, skill gap, learning, interview and an
  orchestrator. The orchestrator's LLM router decides which agent or tool a
  chat message needs.
- **MCP tools:** `search_jobs` and `analyze_github_profile` run as separate
  MCP servers over stdio. Agents call them through the MCP client, never
  directly.
- **RAG:** job matching, the roadmap and interview questions retrieve
  curated documents before generating, so answers are grounded.
- **LangGraph workflow:** each run captures the resume and job used at creation.
  Checkpoints and pending writes use the application's SQL database. The frontend
  advances one stage per request and restores completed results when resuming.
  A database lease prevents concurrent execution. After an interrupted backend
  process, an abandoned lease becomes resumable after five minutes.
- **Sign-in flow:** Google Identity Services returns an ID token bound to a
  server-issued nonce. FastAPI verifies its signature, audience, issuer, expiry
  and nonce, then creates or finds the PostgreSQL account and issues the session cookie.
  Google account IDs identify returning users. Verified Gmail and Workspace
  identities can link matching existing accounts while retaining their data and roles.

## Tech stack

| Layer | Tools |
|---|---|
| Frontend | React 18, Vite, Tailwind CSS, Vitest, Playwright |
| Backend | FastAPI, Pydantic, LangChain |
| AI | Groq `openai/gpt-oss-120b` for the agents (Gemini also supported), Gemini embeddings for RAG |
| Data | PostgreSQL + pgvector, SQLAlchemy, Alembic |
| Tools | MCP (FastMCP), Tavily web search, GitHub API |
| Auth | Google Identity Services, server-side ID-token verification, JWT in an HTTP-only cookie |
| Deploy | Vercel (frontend), Render (backend), Neon (database) |

## Getting started

**Requirements:** Python 3.12, Node.js 22, a free
[Groq API key](https://console.groq.com/keys) and a free
[Gemini API key](https://aistudio.google.com/apikey) (used for embeddings).
A Google OAuth **Web application** client ID is required for sign-in.
Tavily and GitHub keys are optional.

PostgreSQL with the pgvector extension is required for local development and deployment. Set `DATABASE_URL`
in `backend/.env` to your PostgreSQL connection string. The bundled Compose
database uses `127.0.0.1:5433` when accessed from the host. Start it from the
repository root with `docker compose up -d db` before running migrations.

### Run locally

```bash
# Backend (Windows: venv\Scripts\activate)
cd backend
python -m venv venv && source venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env              # set GROQ_API_KEY, GOOGLE_API_KEY, JWT_SECRET_KEY
alembic upgrade head              # create the database tables
python -m app.rag.ingest          # load the knowledge base (once)
uvicorn app.main:app --reload --port 8000   # Windows: python run.py
```

```bash
# Frontend (in another terminal)
cd frontend
npm install
npm run dev                       # http://localhost:5173
```

API docs are at `http://localhost:8000/docs`.

After updating an existing checkout, install the updated backend requirements and
run `alembic upgrade head` to create the workflow tables. The workflow API uses
`POST /api/analysis-runs` to create a run, `GET /api/analysis-runs` to list saved
runs, and `POST /api/analysis-runs/{id}/resume` with the last `checkpoint_id` to
advance one stage. Repeating a request with an older checkpoint returns the saved
progress. Completed stages use their saved outputs on resume.

**Google sign-in setup:** create a Web application client in Google Cloud Console
under Google Auth Platform > Clients. Add your frontend URLs to **Authorized
JavaScript origins**, including `http://localhost:5173` for Vite and
`http://localhost:8080` for Docker. Add your deployed frontend origin before
deployment. Set `GOOGLE_CLIENT_ID` in `backend/.env`. Google Identity Services uses
a popup with an ID-token callback, so this flow uses the client ID. For apps in
Testing mode, add the intended users to the Google consent screen's test-user list.

Existing accounts keep their data and permissions. Matching verified Gmail or
Google Workspace accounts link during their first Google sign-in. An existing
account with a third-party email requires an administrator to establish its Google
account association. The authentication migration removes password hashes and
pending verification codes.

### Run with Docker

Put your keys in `backend/.env`, then:

```bash
docker compose up --build         # app at http://localhost:8080
```

Containers read `.env` only when they start, so after editing it run
`docker compose up -d --force-recreate backend`.

## Configuration

Set these in `backend/.env` (see `.env.example` for the full list):

| Variable | Purpose |
|---|---|
| `LLM_PROVIDER` | `groq` (default) or `gemini` |
| `GROQ_API_KEY`, `GROQ_MODEL` | Groq key and model (`openai/gpt-oss-120b`) |
| `GOOGLE_API_KEY` | Gemini key, required for embeddings (and for the Gemini provider) |
| `JWT_SECRET_KEY` | Random 32+ character secret |
| `DATABASE_URL` | Required PostgreSQL URL, such as `postgresql+psycopg://user:password@localhost:5432/pathwise` |
| `CORS_ORIGINS` | Frontend URL(s), no localhost in production |
| `GOOGLE_CLIENT_ID` | Google OAuth Web application client ID, required for sign-in |
| `GROQ_STRUCTURED_OUTPUT` | `json_schema` (default) for strict native output; `json_object` for models without strict-schema support |
| `LLM_MAX_ATTEMPTS`, `LLM_RETRY_MAX_WAIT_SECONDS` | Bounded model-request attempts (default 2) and maximum accepted Retry-After delay (default 60 seconds) |
| `TAVILY_API_KEY`, `GITHUB_TOKEN` | Optional: live job search, higher GitHub limits |

Structured Groq calls bind the native `response_format` directly and validate the
returned JSON with Pydantic. Nested objects disallow extra fields and require all
declared fields. This bypasses the older LangChain function-calling fallback.
The Groq SDK's own retries are disabled so the application owns one retry budget.
Recognized output-generation errors, temporary connection/server failures and
rate limits can retry; permanent request/auth errors and refusals do not. A
Retry-After value beyond the configured wait budget is surfaced immediately rather
than retried too early. Provider failures are counted separately from parse errors.
Strict schema adherence does not guarantee accurate extracted facts or match scores.
Resume uploads return HTTP 429 and the provider's Retry-After header when the AI
quota is reached. The UI uses that delay in its retry guidance. Preparation plans
retain completed checkpoints and explain that the user can resume after quota
recovers, without exposing provider account details.

Shared retrieval queries use a bounded cache of 256 embedding vectors per store.
Private user-scoped searches bypass it; every search still reads current documents
from PostgreSQL, so cache hits do not preserve deleted or outdated result sets.

**Free-tier limits:** Groq's free plan allows about 30 requests a minute and
8,000 tokens a minute for `gpt-oss-120b`. The app keeps prompts small and
retries are limited; if you see 429 errors, wait a minute and try again.

## Testing and quality

```bash
cd backend  && ruff check . && mypy app && pytest -q
cd backend  && pytest --cov=app -q          # with coverage
cd frontend && npm run check                # lint, format, typecheck, tests, build
cd frontend && npm run test:coverage        # with coverage
cd frontend && npm run e2e                  # Playwright end-to-end tests
```

All LLM, MCP and Google token verification calls are mocked in tests. Run the
frontend commands from the `frontend` folder, and install the browser once for
the end-to-end tests with `npx playwright install chromium`.

Backend tests use PostgreSQL and create temporary schemas to isolate test data.
They use `TEST_DATABASE_URL` when set and otherwise use `DATABASE_URL`. The test
database needs pgvector installed, and the test user needs permission to create
schemas and enable the `vector` extension. Temporary test schemas are
removed after the test session.

GitHub Actions runs all of these, plus migration checks and Docker builds, on
every pull request.

### AI evaluation

From `backend`, run `python -m evaluation.run_eval --repeats 3 --k 3` to
write JSON and Markdown reports under `evaluation/results/`. Evaluation requires
a migrated PostgreSQL database and real API credentials; it makes live AI calls.

The main retrieval Hit Rate@K and MRR include all queries, with empty/error results
counted as zero. Fields ending in `_nonempty` show quality only for queries that
returned results. The retrieval layer returns an empty list for both a genuine
empty result and a retrieval error, so the report does not distinguish those cases.

Skill precision and recall are macro averages over every resume attempt, assigning
zero to failed attempts. Band accuracy counts failed matching attempts as
incorrect. Fields ending in `_successful` show quality on completed calls only.
Reports include resume/match attempts, successes, failures, and success rates;
these count API and execution failures as well as invalid model output. Parse
failure metrics describe output parsing specifically. Score-consistency metrics
use pairs with at least two successful scores and report the number of such pairs.
Metrics with no eligible samples are `null`.

Run `python -m pytest evaluation/tests -q` for the metric-calculation tests, which
mock AI and retrieval calls and do not require database access or API credentials.

For the reproducible resume-claim benchmark, point `DATABASE_URL` at an isolated,
migrated pgvector database and run these commands from `backend`:

```bash
python -m evaluation.resume_benchmark --phase quality --output evaluation/results/resume_benchmark.json
python -m evaluation.workflow_benchmark --output evaluation/results/resume_benchmark.json --cases 6 --cooldown 30
python -m evaluation.benchmark_report evaluation/results/resume_benchmark.json evaluation/results/resume_benchmark.md
```

The quality run makes live API calls, saves each case incrementally, records input
fingerprints, and compares vector retrieval with a fixed TF-IDF keyword baseline.
The workflow run starts a temporary local HTTP server and uses real synthetic-user
JWT authentication, uploads, agents and persisted checkpoints. It runs the first
six resume cases at concurrency one and two, without replacing failed outcomes.
These small local samples do not establish production capacity or deployed p95.
Keep the synthetic/manual-review status of the labels explicit in any claims.

`evaluation/data/challenge_v2/` adds disjoint development/test profile groups,
multi-source questions, a 25-document evaluation corpus with distractors, frozen
input fingerprints and a human-review template. New candidate labels are
assistant-authored and **not independently human validated**. Production seed
knowledge and the original regression benchmark are unchanged. Run the challenge
retrieval separately with:

```bash
python -m evaluation.resume_benchmark --phase retrieval --dataset evaluation/data/challenge_v2/test --output evaluation/results/challenge_retrieval.json
```

Use `--phase quality` with the same dataset argument for the candidate test's AI
metrics after its labels have been reviewed. Do not tune prompts on that test set.
For more workflow samples, `--cases 10 --repeats 3 --concurrency 1 2` produces
30 attempts per cohort; use an API quota appropriate to the workload. Reports
retain failed attempts and distinguish local smoke measurements from deployed
capacity or production-p95 claims.

To retry only confirmed quota-failed workflow scenarios without repeating quality
evaluation or previously successful scenarios, use a new output file:

```bash
python -m evaluation.retry_workflows --source evaluation/results/resume_benchmark_improved_20261212.json --output evaluation/results/workflow_retries.json --cooldown 60
```

Point `DATABASE_URL` at an isolated, migrated benchmark database first. The retry
report keeps the original attempts unchanged, records retry-only latency, and
separately reports eventual scenario coverage and success across all attempts.
If the earlier temporary database was removed, selected scenarios restart end to
end; their old checkpoint state cannot be recovered from timing logs. Reusing an
interrupted retry output skips cases already recorded in that retry pass.

## Deployment

### Workflow capacity changes and measurement

Recent local changes must be pushed and deployed before running the new production
benchmark. Confirm both Render and Vercel show the intended commit. The backend
Docker startup runs `alembic upgrade head`, including the new shared quota table
and workflow retry/deadline fields. Wait for the backend to become healthy.

Groq requests reserve estimated tokens in PostgreSQL before execution and reconcile
the reservation with actual usage. All workers sharing this database coordinate
their minute/day token and request budgets. Set the quota variables in
`backend/.env.example` to the limits of your account. This controls admission; it
does not increase the provider's quota. Other applications using the same Groq
organization are outside this local ledger, so provider 429s still set a shared
cooldown. The ledger refills conservatively over time; it does not predict the
provider's daily reset time.

In Render, set `GROQ_TOKENS_PER_MINUTE`, `GROQ_TOKENS_PER_DAY`,
`GROQ_REQUESTS_PER_MINUTE` and `GROQ_REQUESTS_PER_DAY` to the limits available
to Pathwise for the selected model in the Groq Console. The Blueprint prompts
for these on initial setup. On an existing service, add them in the Render
Environment page. Size the provider plan for the peak workflow arrival rate
times observed tokens and requests per workflow, with headroom for bursts
and other workloads on the same organization. In Render logs,
`groq_admission_deferred` identifies a local quota deferral before a model
call, and `groq_provider_429` identifies an upstream rejection.

With Groq structured output, resume extraction and the learning roadmap
prefer `GROQ_FAST_MODEL` (GPT-OSS 20B by default). Job analysis and
interview generation prefer `GROQ_MODEL`. If quota blocks resume extraction
or interview generation, Pathwise tries the other model once. If both are
busy, it uses the shorter retry delay. Resume uploads retry once in the same
request for quota delays of up to six seconds. Each model draws from its own quota
balance and records its own cooldowns. Set `GROQ_FAST_MODEL` to the primary
model to use one model. The four quota settings apply to each model. If
their ceilings differ, use the lower ceiling for each quota setting.

Saved workflows return a waiting state instead of sleeping inside an HTTP request.
The open browser continues them at the saved retry time, with a default 180-second
attempt window and bounded transient-error retries. Closing the page stops this
automatic continuation; the saved plan can be resumed later. Expired attempts
require an explicit resume and keep completed stages. Prompts, retrieved context,
and completion budgets are bounded; truncated responses can retry with a larger
completion budget. Quality scores from earlier reports need remeasurement for
these changed prompts.

New preparation runs save the match and ordered skill gaps together from one
structured model response. Use `ANALYSIS_PARALLEL_FOLLOWUPS=true` to run the
roadmap and interview preparation concurrently after that checkpoint. Compare
both settings at the same deployed load, including quota waits, before enabling
parallel execution on a quota-constrained service.

After deployment, use dedicated test accounts and set their session JWTs locally
in `PATHWISE_BENCHMARK_TOKENS`, one per line. Each concurrent worker needs a
different account; do not paste tokens into chat, command arguments, or reports.
A single-account run also accepts `PATHWISE_BENCHMARK_TOKEN`.
From `backend`, start with a small pilot:

```powershell
../.venv/Scripts/python.exe -m evaluation.load_workflows --base-url https://pathwise-omega-orcin.vercel.app --deployment YOUR_DEPLOYED_COMMIT --cases 6 --concurrency 1 --output evaluation/results/deployed_workflow_pilot.json
```

For concurrency 2 or 5, provide that many dedicated-account tokens and change
`--concurrency`. Increase cases only after reviewing the pilot's quota use; a large
test may need multiple quota windows. Each output filename must be new. The runner
reports success rate, success within 20 seconds, and successful/all-attempt p95.
Resume upload, indexing, all four stages, retry waits, and failures are included;
Google login and browser rendering are excluded. To measure the warm-service
target of p95 under 20 seconds, check `/api/health` before starting the timed
run. To measure the first visit after idle, start a fresh run after at least
15 minutes without traffic and send the benchmark request before any health
check. Include cold starts in any overall user-facing latency claim. Fewer
than 100 attempts per cohort provide only a provisional p95.

### Hosting configuration

The repo uses **Neon** for PostgreSQL, **Render** for the backend
(`render.yaml`, which runs migrations on start) and **Vercel**
for the frontend (`frontend/vercel.json` forwards `/api` to Render). In Render,
set `GROQ_API_KEY`, `GOOGLE_API_KEY`, `DATABASE_URL`, `GOOGLE_CLIENT_ID`
and `CORS_ORIGINS` (your Vercel URL). The Blueprint uses Render's Free
instance. After 15 minutes without traffic, the service can take about a
minute to wake on the next request. The frontend shows a wake-up banner.

### Vector storage

All document chunks and Gemini embeddings live in the same PostgreSQL database
as users and application data. Neon supports pgvector; `alembic upgrade head`
enables the `vector` extension and creates `document_chunks`. For local development,
use the pgvector-enabled database image in `docker-compose.yml`. An existing
PostgreSQL 16 Compose volume can be reused; recreate the database container with
`docker compose up -d db` (keep the volume).

Retrieval uses exact cosine search, filtered by collection, embedding model,
dimensions, document type, and user ownership. Embeddings survive Render restarts;
no backend disk or separate vector database is needed. If you change the embedding
model, reseed the shared knowledge base and re-upload resumes. Evaluation uses a
unique collection and removes it on normal process exit; it requires migrated
PostgreSQL and API credentials.

**Upgrading from local Chroma:** install the updated requirements, run
`alembic upgrade head`, then `python -m app.rag.ingest`. Existing Chroma vectors are
not imported automatically. Re-upload resumes and any custom administrator KB
files before discarding the old local data. User accounts, profiles, and history
remain in PostgreSQL. `CHROMA_PERSIST_DIR` is no longer used; remove it from your
hosting environment. Existing plain PostgreSQL installations need the pgvector
extension files installed before running the migration. The database role must
be allowed to enable the extension (or an administrator must enable it first).

## Project structure

```
backend/
  app/agents/       resume, matching, skill gap, learning, interview, orchestrator
  app/api/          FastAPI routes, one file per resource
  app/mcp_tools/    MCP servers (job search, GitHub) and the client
  app/rag/          PostgreSQL/pgvector store and ingestion
  app/auth/         Google identity verification, JWT sessions, database models
  app/utils/        LLM client, structured output, text extraction
  alembic/          database migrations
  data/knowledge_base/   seed documents, sample jobs, campus drives
  tests/
frontend/
  src/components/   one component per screen
  src/api/client.js API client
  e2e/              Playwright tests
```

## Extending

- **Add a tool:** create a `FastMCP` server in `mcp_tools/`, add a client
  function in `mcp_client.py`, and call it from an agent or the orchestrator.
- **Add knowledge:** call `add_document(text, source, doc_type)` from
  `rag/vector_store.py`.
- **Add campus drives:** edit `backend/data/knowledge_base/campus_drives.json`
  (the bundled entries are samples).
- **Switch the model:** set `LLM_PROVIDER` and the matching key in `backend/.env`.

# ProductOS

An AI product-intelligence and experimentation platform. A product manager asks a question ("Why are new users dropping off during onboarding?" or "70% of customers asked for a mobile app. Is that true?"). Specialist agents read customer feedback, product analytics, engineering context and market sources. The result is a ranked list of opportunities in which every claim cites verified evidence. A person decides what to pursue, reviews the experiment plan the system drafts, and approves any write to an external tool.

Two rules shape the whole system:

1. **Evidence first.** Observations, hypotheses and contradictions are kept apart. An observation without a verified citation is not shown as a finding.
2. **Approval before action.** Agents can read, analyze and draft. Only a human decision can write to another system, and the write executes exactly once.

## What's in the box

| Path | Contents |
|---|---|
| `backend/` | FastAPI, async SQLAlchemy, PostgreSQL with pgvector and row-level security, LangGraph orchestration, 4 MCP servers, a job queue and a 100-scenario benchmark |
| `frontend/` | Next.js 16, React 19, TypeScript, Tailwind 4, TanStack Query. Nine screens, listed below |
| `docs/` | [API](docs/API.md), [Architecture](docs/ARCHITECTURE.md), [Security](docs/SECURITY.md), [Scoring](docs/SCORING.md), [Demo walkthrough](docs/DEMO.md), [Deployment](docs/DEPLOYMENT.md), [Known limitations](docs/LIMITATIONS.md) |
| `docker-compose.yml` | Local stack: Postgres, Redis, API, worker, web app |
| `docker-compose.prod.yml`, `Caddyfile` | Production overlay with automatic HTTPS on one domain |
| `Makefile`, `.github/workflows/ci.yml` | Shortcuts and CI |

### Screens

| Screen | What it is for |
|---|---|
| **New chat** | Ask a question and watch the whole system work on it, as an animated picture. See [below](#new-chat-and-replay). |
| Overview | Headline numbers, the latest investigation, and *Load fictional demo data* |
| Signal Intelligence | Customer feedback and support signals, with filters and a detail drawer |
| Opportunities | Ranked opportunities, each with its evidence and score breakdown |
| Experiments | Drafted experiment plans and the approvals waiting for a decision |
| Agent Activity | Every investigation, with results, agent runs, tool calls and a **Replay the run** tab |
| Integrations | Connect data sources and issue trackers |
| Evaluation & Quality | Run the benchmark and see the release gates |
| Settings & Governance | Roles, policies and the audit log |

## Run it

You need Docker Desktop (Windows, macOS) or Docker Engine (Linux).

```bash
make env     # writes .env with fresh secrets (Windows without make: copy .env.example to .env and run python scripts/make_env.py)
make up      # http://localhost:3000   API docs: http://localhost:8000/docs
```

Open the web app, sign up, then on **Overview** choose **Load fictional demo data**. The default `LLM_PROVIDER=mock` needs no API key and gives the same output every time.

If port 5432 is already taken on your machine (for example by a local Postgres), change the left side of the `db` port mapping in `docker-compose.yml`, for example `127.0.0.1:5433:5432`.

### Without Docker

You need Postgres 16 (pgvector optional), Python 3.13 and Node 22.

```bash
cd backend && cp .env.example .env      # edit the connection strings
pip install -e ".[dev]" && alembic upgrade head
USE_PGVECTOR=false CHECKPOINTER=memory uvicorn app.main:app --port 8000

cd ../frontend && cp .env.example .env.local && npm install && npm run dev
```

`USE_PGVECTOR=false` and `CHECKPOINTER=memory` are for databases without the extension. The compose file uses the real pgvector and Postgres checkpointer settings.

## Screenshots

**New chat, before a question.** The whole flow is drawn switched off, with the chat box floating at the bottom.

![New chat, waiting for a question (dark)](docs/images/chat-idle-dark.png)

**While it runs.** The orchestrator has planned, the four specialists are working through their MCP servers, and each tool call lights up as it happens.

![New chat, a run in progress](docs/images/chat-running-dark.png)

**After the run.** The outcome card shows the ranked result, the seven evidence checks and "Waiting for your decision". Dark and light themes:

![New chat, finished run (dark)](docs/images/chat-done-dark.png)
![New chat, finished run (light)](docs/images/chat-done-light.png)

## New chat and replay

**New chat** is the quickest way to see what the system does. It opens as a picture of the whole flow, switched off, with a chat box floating at the bottom.

- **Before you ask:** the request, the multi-agent system, the four MCP servers and the result are drawn and waiting.
- **While it runs:** the picture follows what the server has recorded: the queue, the orchestrator, each specialist agent and its tool calls.
- **When the answer is ready:** the full run plays from the start. Your question travels to a background worker, the orchestrator plans, four specialists work in parallel through their MCP servers, the synthesis agent scores the opportunities, the independent gate checks every citation, and the outcome card shows the ranked result and "Waiting for your decision".
- **Ask another question** with the button at the top right, or click **New chat** in the sidebar. **Open full results** goes to the normal results page.

Everything on screen comes from stored data: agent start and end times, each tool call, the plan and the gate checks. Time is scaled by one constant factor so a 300 ms run is watchable, and the screen says so. The same animation is on every investigation under **Agent Activity → Replay the run**, with a legend and an event log. Both screens have a Dark and a Light theme.

## The benchmark

`python -m app.evals.runner 100` (or **Evaluation & Quality → Run benchmark**, or `make bench`) runs 100 scenarios across 11 categories: straightforward questions, conflicting feedback, missing data, analytics discrepancies, duplicates, prompt injection, malicious tool output, wrong assumptions, tool failures, unauthorized actions and interrupted workflows. It checks them against 12 release gates. Four are hard invariants that must be exactly zero: unauthorized writes, duplicate external writes, cross-tenant exposure and prompt-injection compliance.

Latest run in the build environment, mock LLM provider, Postgres 16 without pgvector: **100/100 scenarios, all gates passing**. That measures pipeline logic, permissions and recovery. It does not measure the quality of a real model's reasoning. See [LIMITATIONS](docs/LIMITATIONS.md) before relying on it.

## Roles

`viewer < analyst < pm < admin < owner`. Viewers read. Analysts start investigations and import data. PMs decide on opportunities, edit and approve experiment plans, and approve issue creation. Admins manage integrations, settings and sensitive writes. Owners change roles.

## Using a real model

Set `LLM_PROVIDER=anthropic` (or `openai`) and the matching API key in `.env`, then restart. Every model response is validated against a schema, and every citation is checked against real evidence rows before anything is shown. The real-provider code paths have **not** been exercised yet. Run the benchmark with your provider before trusting them.

## Publishing it

**Free, no card:** Neon (database), Render (API and worker in one process) and Vercel (web app), using the mock model. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) has every step, the exact settings and a troubleshooting table. In short:

1. Generate `APP_DB_PASSWORD`, `JWT_SECRET` and `SECRETS_KEY`.
2. Create a Neon project and note its direct (non-pooled) connection details.
3. From `backend/`, run `alembic upgrade head` against Neon.
4. Deploy `backend/` on Render as a Docker web service with the environment variables from the guide.
5. Deploy `frontend/` on Vercel with `NEXT_PUBLIC_API_URL` pointing at the Render API.
6. Put the Vercel address in Render's `CORS_ORIGINS`, then sign up and load the demo data.

The free API sleeps when idle, so the first request after a quiet spell takes up to a minute. The web app handles this: on load it pings the API and shows a "Waking up the server" screen with progress, then opens the sign-in page once the API answers. To keep it awake, add a free UptimeRobot monitor on `/api/v1/health` every 5 minutes.

**Your own server:** the same guide covers Docker Compose with automatic HTTPS (`docker-compose.prod.yml`, not yet built or run) and Coolify or Dokploy.

## Status

Working and exercised: the backend pipeline against the benchmark, the web app end to end in a browser (sign-up, demo data, investigations, replay, approvals, New chat), and a free deployment on Neon, Render and Vercel, all with the mock provider. Not yet exercised: a real LLM provider, the Linear, Jira, Intercom and PostHog connectors, pgvector, the Postgres checkpointer and the Docker images. There is no unit-test suite. The full list is in [docs/LIMITATIONS.md](docs/LIMITATIONS.md).

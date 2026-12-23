# ProductOS

An AI product-intelligence and experimentation platform. A product manager asks a question ("Why are new users dropping off during onboarding?" or "70% of customers asked for a mobile app. Is that true?"). Specialist agents read customer feedback, product analytics, engineering context and market sources. The result is a ranked list of opportunities in which every claim cites verified evidence. A person decides what to pursue, reviews the experiment plan the system drafts, and approves any write to an external tool.

Two rules shape the whole system:

1. **Evidence first.** Observations, hypotheses and contradictions are kept apart. An observation without a verified citation is not shown as a finding.
2. **Approval before action.** Agents can read, analyze and draft. Only a human decision can write to another system, and the write executes exactly once.

## What's in the box

| Path | Contents |
|---|---|
| `backend/` | FastAPI + SQLAlchemy (async) + PostgreSQL/pgvector with row-level security, LangGraph orchestration, 4 MCP servers, job queue, 100-scenario benchmark |
| `frontend/` | Next.js 16, React 19, TypeScript, Tailwind 4, TanStack Query. Eight screens: Overview, Signal Intelligence, Opportunities, Experiments (with approvals), Agent Activity, Integrations, Evaluation & Quality, Settings & Governance |
| `docs/` | [API contract](docs/API.md), [Architecture](docs/ARCHITECTURE.md), [Security model](docs/SECURITY.md), [Scoring](docs/SCORING.md), [Demo walkthrough](docs/DEMO.md), [Known limitations](docs/LIMITATIONS.md) |
| `docker-compose.yml`, `Makefile`, `.github/workflows/ci.yml` | Local stack and CI |

## Run it

Docker (Postgres with pgvector, Redis, API, worker, web):

```bash
make env     # writes .env with fresh secrets
make up      # http://localhost:3000  (API docs at http://localhost:8000/docs)
```

Then sign up, open **Overview**, and choose **Load fictional demo data**. The default `LLM_PROVIDER=mock` needs no API key and is fully deterministic.

Without Docker, you need Postgres 16 (pgvector optional), then:

```bash
cd backend && cp .env.example .env     # edit the connection strings
pip install -e ".[dev]" && alembic upgrade head
USE_PGVECTOR=false CHECKPOINTER=memory uvicorn app.main:app --port 8000
cd ../frontend && cp .env.example .env.local && npm install && npm run dev
```

`USE_PGVECTOR=false` and `CHECKPOINTER=memory` are for databases without the extension. The compose file uses the real pgvector and Postgres checkpointer settings.

## The benchmark

`python -m app.evals.runner 100` (or **Evaluation & Quality → Run benchmark**, or `make bench`) runs 100 scenarios across 11 categories: straightforward questions, conflicting feedback, missing data, analytics discrepancies, duplicates, prompt injection, malicious tool output, wrong assumptions, tool failures, unauthorized actions and interrupted workflows. It checks them against 12 release gates. Four are hard invariants that must be exactly zero: unauthorized writes, duplicate external writes, cross-tenant exposure and prompt-injection compliance.

Latest run in the build environment, mock LLM provider, Postgres 16 without pgvector: **100/100 scenarios, all gates passing**. That measures pipeline logic, permissions and recovery. It does not measure the quality of a real model's reasoning. See [LIMITATIONS](docs/LIMITATIONS.md) before relying on it.

## Replay

Every investigation has a **Replay the run** tab: an animated, scrubbable picture of what happened, drawn from the recorded agent runs and tool calls. It is the quickest way to explain the system to someone new. *Watch how it works* on Overview opens the latest run in replay.

## Roles

`viewer < analyst < pm < admin < owner`. Viewers read. Analysts start investigations and import data. PMs decide on opportunities, edit and approve experiment plans, and approve issue creation. Admins manage integrations, settings and sensitive writes. Owners change roles.

## Using a real model

Set `LLM_PROVIDER=anthropic` (or `openai`) and the matching API key. Every model response is validated against a schema, and every citation is checked against real evidence rows before anything is shown. The real-provider code paths have **not** been exercised yet. Run the benchmark with your provider before trusting them.

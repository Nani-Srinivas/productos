# Architecture

```
Browser (Next.js)  ──HTTPS──▶  FastAPI  ──▶  PostgreSQL (RLS, pgvector)
                                  │               ▲
                                  ▼               │
                       jobs table (SKIP LOCKED)   │
                                  │               │
                              Worker ──▶ LangGraph ──▶ MCP client ──▶ 4 MCP servers ──▶ DB / external APIs
                                                    └─▶ Model gateway (mock | anthropic | openai)
```

## Request path

Every authenticated request opens one database transaction through `deps.principal`. The role comes from the user's `memberships` row, not from the token. The transaction sets two settings, `app.current_org` and `app.current_user`, from an SQLAlchemy `after_begin` hook. PostgreSQL row-level security reads them, so a missing `WHERE organization_id = …` in application code can't leak another tenant's rows. The transaction commits before the response is sent (`scope="function"` on the dependencies).

## Investigations

`POST /investigations` stores a row and enqueues a `run_investigation` job. A worker runs the LangGraph graph:

```
plan → [customer_voice ‖ analytics ‖ technical_context ‖ market_intelligence] → synthesize → policy gate → finalize
```

- The **orchestrator** plans, in `standard` mode or `claim_check` mode when the question asserts a number.
- Each **specialist** is restricted by policy to specific MCP tools and mints its own short-lived, tenant-bound token scoped to `read`, `analyze` and `draft`.
- **Opportunity synthesis** clusters findings, computes scope and confidence in code, and asks the model only for prose and suggested score inputs.
- The **Evidence & Policy Gate** is independent code. It checks output schemas, that every cited evidence id exists, is verified and belongs to this workspace, that each observed fact is backed by evidence or a deterministic query, that no external write ran, that no instruction-like text reached generated output, and that all evidence resolved under RLS. A failing gate blocks the opportunity.
- State is checkpointed (Postgres in production, memory in tests). A crashed run resumes from its last checkpoint without repeating tool calls.

Experiment drafting is a second graph: draft, then `interrupt()` for PM review, then finish.

## Approvals

`pending → approved → executed`, or `rejected`, `failed`, `expired`. An approval stores the exact payload and its hash. On approve, the executor re-verifies the role and hash, takes a row lock, mints a write-scoped MCP token, calls `engineering.create_issue`, and records `executed_at`. Replays are no-ops. Agents are never issued write scopes.

## MCP servers

Built on the `mcp` Python SDK. They run in-process by default and over streamable HTTP with `python -m app.mcp_servers.standalone` (`MCP_TRANSPORT=http`). Each validates a bearer token whose audience is that server and whose tenant matches the call.

| Server | Tools (permission) |
|---|---|
| `customer_data` | search_feedback, get_feedback_by_id, search_support_tickets, get_customer_segments (read); get_feedback_trends (analyze) |
| `product_analytics` | get_funnel, get_retention, get_feature_usage, compare_cohorts, get_metric_trend (analyze) |
| `engineering` | search_issues, get_issue_details, search_pull_requests, get_release_history (read); create_issue (write); update_issue, close_issue (sensitive_write) |
| `market_intelligence` | search_market_sources, get_competitor_profile, get_source_details (read); compare_product_features (analyze) |

Tool output is treated as untrusted. Instruction-like text is quarantined before an agent sees it.

## Data model (38 tables)

Tenancy and access: `organizations, users, memberships, workspaces, projects, secrets`.
Sources: `integrations, sync_jobs, dead_letters, processed_webhooks, raw_records, customers, signals, documents, document_chunks, analytics_events, eng_items, market_sources`.
Evidence and reasoning: `evidence, investigations, agent_runs, agent_tasks, tool_executions, findings, finding_evidence, opportunities, opportunity_evidence, opportunity_findings, decisions`.
Experiments and actions: `experiments, experiment_metrics, experiment_results, approvals`.
Platform: `scoring_configs, audit_logs, evaluations, eval_runs, jobs`.

Every tenant table has `organization_id` with forced RLS. `audit_logs` is insert-only for the application role.

## Background work

The `jobs` table is a queue (`FOR UPDATE SKIP LOCKED`, dedupe keys, retries with backoff, dead-letter hooks). Job kinds: `run_investigation`, `draft_experiment`, `sync_integration`, `eval_run`. A scheduler expires stale approvals, flags stale data, enforces retention and schedules syncs. In development the API process runs the worker. In compose, a separate `worker` service does.

## Observability

OpenTelemetry tracing (set `OTEL_EXPORTER_OTLP_ENDPOINT`), JSON logs in production, and LangSmith when its standard environment variables are set. Every tool call, agent run and decision is a database row, visible on the **Agent Activity** screen.

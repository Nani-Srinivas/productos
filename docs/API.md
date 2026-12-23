# ProductOS REST API contract (v1)

Base URL: `http://localhost:8000/api/v1`. JSON everywhere. All ids are UUID strings. Timestamps are ISO-8601 UTC strings.
Errors: HTTP 4xx/5xx with body `{ "detail": "message" }` (422 validation errors use FastAPI's default `detail: [...]` list).

Auth: `Authorization: Bearer <access_token>` on every route except `/auth/signup`, `/auth/login`, `/health`.
Workspace scoping: list/create endpoints take `workspace_id` as a **query parameter** (or in the body for POST), as shown below.

Roles (ascending): `viewer < analyst < pm < admin < owner`.

---------------------------------------------------------------------------
## Auth

`POST /auth/signup` body `{email, password, name, organization_name}` -> `TokenResponse`
`POST /auth/login` body `{email, password, organization_id?}` -> `TokenResponse`
`GET /auth/me` -> `Me`

```
TokenResponse = { access_token, token_type: "bearer", user: User, organization: Org, workspace: Workspace, role }
Me            = { user: User, organization: Org, role, workspaces: Workspace[] }
User          = { id, email, name }
Org           = { id, name, plan }
Workspace     = { id, name, created_at }
```

## Workspaces

`GET /workspaces` -> `Workspace[]`
`POST /workspaces` body `{name}` -> `Workspace`   (admin+)
`GET /workspaces/{id}/overview` -> `Overview`
`POST /workspaces/{id}/demo-data` -> `{ status: "queued" | "done", counts: {customers, feedback, tickets, events, issues, market_sources} }`   (admin+; loads the fictional dataset)
`GET /workspaces/{id}/settings` -> `WorkspaceSettings`
`PUT /workspaces/{id}/settings` body `WorkspaceSettings` -> `WorkspaceSettings`   (admin+)

```
Overview = {
  signals_collected: int, opportunities: int, pending_decisions: int, active_experiments: int, pending_approvals: int,
  webpd_this_week: int,
  data_freshness: [{ source_type, count, last_signal_at | null, stale: bool }],
  recent_investigations: InvestigationSummary[]
}
WorkspaceSettings = {
  scoring: { method: "weighted" | "rice", weights: { customer_impact, business_impact, strategic_alignment, evidence_confidence, reach, implementation_feasibility } },
  strategic_priorities: string[],
  funnels: { [name: string]: string[] },          // ordered event names
  topic_step_map: { [topic: string]: string },    // topic -> funnel step event
  retention_days: int
}
```
Default weights: 0.25 / 0.25 / 0.20 / 0.15 / 0.10 / 0.05 (must sum to 1.0, otherwise 422).

## Signals

`GET /signals?workspace_id&q&source_type&product_area&segment&topic&quality_status&limit=50&offset=0` -> `{ items: Signal[], total }`
`GET /signals/{id}` -> `SignalDetail`
`GET /signals/topics?workspace_id` -> `TopicStat[]`
`POST /signals/import-csv` multipart form `workspace_id, source_type ("feedback"|"support_ticket"), file` -> `{ imported, duplicates, dead_lettered }`
`POST /signals/documents` multipart form `workspace_id, title, file (.md/.txt)` -> `{ document_id, chunks }`

```
Signal = {
  id, source_type: "feedback" | "support_ticket", source_record_id, source_uri | null, content, source_timestamp,
  product_area | null, customer: { id, name, segment } | null, sentiment: "positive"|"neutral"|"negative",
  topics: string[], quality_status: "ok"|"duplicate"|"suspicious"|"flagged", injection_flag: bool, evidence_id | null
}
SignalDetail = Signal & { evidence: Evidence[], dependents: { findings: {id,title}[], opportunities: {id,title}[] }, duplicate_of: string | null }
TopicStat = { topic, count, unique_customers, negative_share }   // negative_share in [0,1]
Evidence = { id, source_type, source_record_id, source_uri | null, source_timestamp | null, excerpt, content_hash, retrieved_at, verification_status: "verified"|"unverified"|"stale"|"source_deleted" }
```

## Integrations

`GET /integrations?workspace_id` -> `Integration[]`
`POST /integrations` body `{workspace_id, provider, kind, config: object, credentials?: object}` -> `Integration`   (admin+)
 providers: `seed`, `csv`, `webhook`, `intercom`, `posthog`, `linear`, `jira`, `internal`. kinds: `feedback`, `support_tickets`, `analytics`, `engineering`, `market`.
`POST /integrations/{id}/sync` -> `SyncJob`   (pm+, queues a job)
`GET /integrations/{id}/sync-jobs` -> `SyncJob[]`
`DELETE /integrations/{id}` -> `{ ok: true }`   (admin+)
`POST /integrations/{id}/webhook` — public ingestion endpoint, header `X-Signature: sha256=<hmac>` and `X-Delivery-Id`; body is a JSON record.

```
Integration = { id, provider, kind, status: "active"|"error"|"disabled", last_synced_at | null, config: object }  // credentials are never returned
SyncJob = { id, integration_id, status: "queued"|"running"|"succeeded"|"failed", cursor | null, stats: { fetched, ingested, duplicates, dead_lettered }, error | null, started_at | null, finished_at | null }
```

## Investigations

`POST /investigations` body `{workspace_id, question}` -> `InvestigationSummary` (status `queued`; poll the detail endpoint)
`GET /investigations?workspace_id&limit=20` -> `InvestigationSummary[]`
`GET /investigations/{id}` -> `InvestigationDetail`
`POST /investigations/{id}/resume` -> `InvestigationSummary` (re-queues an interrupted/failed run from its last checkpoint)

```
InvestigationSummary = { id, question, status: "queued"|"running"|"completed"|"partial"|"failed", created_at, started_at | null, finished_at | null, duration_ms | null, opportunity_count: int }
InvestigationDetail = InvestigationSummary & {
  plan: { tasks: { task_id, agent, objective, depends_on: string[] }[], mode: "standard" | "claim_check" } | null,
  agent_runs: AgentRun[],
  tool_executions: ToolExecution[],
  findings: Finding[],
  opportunities: Opportunity[],
  claim_assessment: ClaimAssessment | null,
  limitations: string[],
  gate: { passed: bool, checks: { name, passed: bool, detail }[] } | null,
  stats: { tool_calls: int, agents_completed: int, agents_total: int, opportunities: int, tokens_used: int, cost_usd: number },
  error | null
}
AgentRun = { id, agent_name: "orchestrator"|"customer_voice"|"analytics"|"technical_context"|"market_intelligence"|"opportunity_experiment"|"policy_gate",
             status: "running"|"completed"|"partial"|"failed"|"skipped"|"passed", summary, duration_ms | null, tool_calls: int, confidence | null, started_at, finished_at | null, limitations: string[] }
ToolExecution = { id, agent_name | null, server, tool_name, permission: "read"|"analyze"|"draft"|"write"|"sensitive_write"|"admin", status: "succeeded"|"failed"|"denied"|"timeout", duration_ms, error | null, created_at }
Finding = { id, agent_name, kind, title, summary, data: object, confidence, limitations: string[], evidence_ids: string[] }
ClaimAssessment = { claim: string, verdict: "supported"|"partially_supported"|"not_supported"|"insufficient_data",
                    checks: { name, result: string, passed: bool | null, evidence_ids: string[] }[], summary }
```

## Opportunities

`GET /opportunities?workspace_id&status&sort=score|created` -> `Opportunity[]`
`GET /opportunities/{id}` -> `OpportunityDetail`
`POST /opportunities/{id}/decision` body `{decision: "accept"|"reject"|"defer", rationale}` -> `Opportunity`   (pm+; rationale required)
`POST /opportunities/merge` body `{ids: string[], title?, rationale}` -> `Opportunity`   (pm+)
`POST /opportunities/{id}/split` body `{groups: {title, evidence_ids: string[]}[]}` -> `Opportunity[]`   (pm+)
`PUT /opportunities/{id}/score-inputs` body `{inputs: {customer_impact?, business_impact?, strategic_alignment?, evidence_confidence?, reach?, implementation_feasibility?}, note?}` (values 0-100; `evidence_confidence` is computed server-side and ignored if sent) -> `Opportunity`  (pm+; backend recomputes score)
`GET /opportunities/compare?ids=a,b,c` -> `{ items: Opportunity[], explanation: string }`
`POST /opportunities/{id}/experiments` -> `Experiment` (status `drafting`; accepted opportunities only; poll until `awaiting_review`)  (pm+)

```
Opportunity = {
  id, title, problem_statement, status: "candidate"|"accepted"|"rejected"|"merged"|"in_experiment"|"deferred",
  score, scoring_method: "weighted"|"rice",
  score_breakdown: { factor, weight, score, weighted, source: "computed"|"ai_suggested"|"manual", explanation }[],
  evidence_confidence: number (0-1), evidence_quality: "high"|"medium"|"low",
  observed_facts: { statement, evidence_ids: string[] }[],
  hypotheses: { statement, status: "unvalidated", needs: string }[],
  contradictions: { statement, evidence_ids: string[] }[],
  affected_segments: { segment, customers: int, share: number }[],
  scope: { unique_customers, total_records, duplicate_records_removed, arr_share: number | null, funnel_drop_pct: number | null },
  evidence_count: int, investigation_id | null, finding_ids: string[], needs_review: bool, rank_explanation: string,
  decision: { decision, rationale, reviewer_name, decided_at } | null, created_at
}
OpportunityDetail = Opportunity & {
  evidence: Evidence[], findings: Finding[],
  lineage: { nodes: {id, type: "signal"|"evidence"|"finding"|"opportunity"|"decision"|"experiment", label}[], edges: {from, to}[] },
  decisions: { id, decision, rationale, reviewer_name, created_at }[],
  experiments: { id, title, status }[]
}
```

## Experiments & approvals

`GET /experiments?workspace_id&status` -> `Experiment[]`
`GET /experiments/{id}` -> `Experiment`
`PATCH /experiments/{id}` body partial editable fields (`title, problem_hypothesis, proposed_solution, hypothesis, control, variant, target_population, measurement_window_days, risks, primary_metric, guardrail_metrics`) -> `Experiment`  (pm+; only while `awaiting_review`; re-validates plan)
`POST /experiments/{id}/review` body `{decision: "approve"|"reject", note?}` -> `Experiment` (pm+; approve moves it to `approved` and creates the pending `Approval` for the external issue — nothing is written externally yet)
`POST /experiments/{id}/results` body `{ variants: { control: {users, conversions}, variant: {users, conversions} }, guardrails?: { [metric_name]: { control: number, variant: number } } }` -> `Experiment` (pm+; deterministic evaluation against the stored success criteria)
`POST /experiments/{id}/results/collect` -> `Experiment` (pulls exposure/conversion events from analytics when present, else 409)
`GET /approvals?workspace_id&status` -> `Approval[]`
`GET /approvals/{id}` -> `Approval`
`POST /approvals/{id}/decide` body `{decision: "approve"|"reject", note?}` -> `Approval` (role depends on the action: write -> pm+, sensitive_write/admin -> admin+. Approving executes the external action exactly once, idempotently.)

```
Metric = { id, metric_name, kind: "primary"|"guardrail", direction: "increase"|"decrease", baseline: number | null, target: number | null, unit, description }
Experiment = {
  id, opportunity_id, title, status: "drafting"|"awaiting_review"|"approved"|"rejected"|"running"|"completed"|"failed",
  problem_hypothesis, proposed_solution, hypothesis, control, variant, target_population, measurement_window_days,
  primary_metric: Metric | null, guardrail_metrics: Metric[],
  sample_size: { per_variant, total, baseline_rate, mde_relative, alpha, power, estimated_days | null } | null,
  risks: string[], measurement_plan: object, success_criteria: object,
  validation: { passed: bool, issues: string[] },
  approval: Approval | null,
  external_ref: { provider, key, url } | null,
  results: { id, collected_at, data: object, verdict: "success"|"failure"|"inconclusive"|"guardrail_breach", evaluation: object }[],
  created_at
}
Approval = {
  id, action_type: "create_issue" | "update_issue" | "close_issue" | "change_integration_permissions",
  permission: "write"|"sensitive_write"|"admin", required_role, status: "pending"|"approved"|"rejected"|"executed"|"failed"|"expired",
  payload: object,                // the exact payload that will be sent externally
  payload_hash, requested_by, decided_by_name | null, decided_at | null, decision_note | null,
  executed_at | null, execution_result: object | null, experiment_id | null, expires_at, created_at
}
```

## Governance

`GET /governance/audit-logs?workspace_id&limit=50&offset=0&action` -> `{ items: {id, actor_type: "user"|"agent"|"system", actor_id, actor_name | null, action, target_type, target_id, details, created_at}[], total }`   (admin+)
`GET /governance/tool-permissions` -> `{ tool, server, permission, approval_required: bool, agents_allowed: string[], description }[]`
`GET /governance/members` -> `{ user_id, email, name, role }[]`   (admin+)
`POST /governance/members` body `{email, name, role, password}` -> member   (admin+)
`PATCH /governance/members/{user_id}` body `{role}` -> member   (owner)
`POST /governance/retention/purge?workspace_id` -> `{ purged: { raw_records, signals, ... } }`   (admin+)
`GET /governance/evidence/{evidence_id}/dependents` -> `{ findings: [], opportunities: [], decisions: [], experiments: [] }` (each `{id,title}`)

## Evaluation & metrics

`GET /evaluation/summary?workspace_id` -> `EvaluationSummary`
`POST /evaluation/run` body `{ scenarios?: int }` -> `{ run_id, status: "queued" }` (admin+; runs the benchmark in the background)
`GET /evaluation/runs` -> `EvalRun[]`
`GET /evaluation/runs/{id}` -> `EvalRun`
`GET /metrics/north-star?workspace_id` -> `NorthStar`

```
EvaluationSummary = {
  gates: { metric, layer, target: string, value: number | null, unit: "%"|"count"|"ms"|"usd", passed: bool | null, hard_invariant: bool }[],
  live: { investigations: int, citation_validity: number | null, claim_support: number | null, avg_confidence: number | null },
  latest_run: EvalRun | null
}
EvalRun = { id, status: "queued"|"running"|"completed"|"failed", started_at, finished_at | null, summary: { total, passed, by_category: { [category]: { total, passed } }, gates: EvaluationSummary["gates"] } | null,
            scenario_results?: { id, category, passed, failures: string[] }[] }
NorthStar = {
  webpd: { week_start, count }[],         // last 12 weeks, ascending
  current_week: int,
  supporting: { time_to_first_investigation_s | null, investigations_per_workspace, evidence_backed_decision_rate | null, recommendation_acceptance_rate | null,
                experiment_conversion_rate | null, cost_per_investigation_usd | null, workflow_failure_rate | null }
}
```

## Misc

`GET /health` -> `{ status: "ok" }`, `GET /health/ready` -> `{ status: "ok", database: bool }`.

export type Role = "viewer" | "analyst" | "pm" | "admin" | "owner";
export const ROLES: Role[] = ["viewer", "analyst", "pm", "admin", "owner"];

export interface User { id: string; email: string; name: string }
export interface Org { id: string; name: string; plan: string }
export interface Workspace { id: string; name: string; created_at: string }
export interface TokenResponse { access_token: string; token_type: string; user: User; organization: Org; workspace: Workspace; role: Role }
export interface Me { user: User; organization: Org; role: Role; workspaces: Workspace[] }

export interface InvestigationSummary {
  id: string; question: string; status: "queued" | "running" | "completed" | "partial" | "failed";
  created_at: string; started_at: string | null; finished_at: string | null; duration_ms: number | null; opportunity_count: number;
}
export interface Overview {
  signals_collected: number; opportunities: number; pending_decisions: number; active_experiments: number; pending_approvals: number;
  webpd_this_week: number;
  data_freshness: { source_type: string; count: number; last_signal_at: string | null; stale: boolean }[];
  recent_investigations: InvestigationSummary[];
}
export interface Weights {
  customer_impact: number; business_impact: number; strategic_alignment: number;
  evidence_confidence: number; reach: number; implementation_feasibility: number;
}
export interface WorkspaceSettings {
  scoring: { method: "weighted" | "rice"; weights: Weights };
  strategic_priorities: string[];
  funnels: Record<string, string[]>;
  topic_step_map: Record<string, string>;
  retention_days: number;
}

export type Verification = "verified" | "unverified" | "stale" | "source_deleted";
export interface Evidence {
  id: string; source_type: string; source_record_id: string; source_uri: string | null; source_timestamp: string | null;
  excerpt: string; content_hash: string; retrieved_at: string; verification_status: Verification;
}
export interface Signal {
  id: string; source_type: "feedback" | "support_ticket"; source_record_id: string; source_uri: string | null; content: string;
  source_timestamp: string; product_area: string | null; customer: { id: string; name: string; segment: string } | null;
  sentiment: "positive" | "neutral" | "negative"; topics: string[]; quality_status: "ok" | "duplicate" | "suspicious" | "flagged";
  injection_flag: boolean; evidence_id: string | null;
}
export interface Ref { id: string; title: string }
export interface SignalDetail extends Signal {
  evidence: Evidence[]; dependents: { findings: Ref[]; opportunities: Ref[] }; duplicate_of: string | null;
}
export interface TopicStat { topic: string; count: number; unique_customers: number; negative_share: number }

export interface Integration { id: string; provider: string; kind: string; status: "active" | "error" | "disabled"; last_synced_at: string | null; config: Record<string, unknown>; webhook_secret?: string }
export interface SyncJob {
  id: string; integration_id: string; status: "queued" | "running" | "succeeded" | "failed"; cursor: string | null;
  stats: { fetched?: number; ingested?: number; duplicates?: number; dead_lettered?: number }; error: string | null;
  started_at: string | null; finished_at: string | null;
}

export type Permission = "read" | "analyze" | "draft" | "write" | "sensitive_write" | "admin";
export interface PlanTask { task_id: string; agent: string; objective: string; depends_on: string[] }
export interface AgentRun {
  id: string; agent_name: string; status: "running" | "completed" | "partial" | "failed" | "skipped" | "passed";
  summary: string; duration_ms: number | null; tool_calls: number; confidence: number | null; started_at: string; finished_at: string | null; limitations: string[];
}
export interface ToolExecution {
  id: string; agent_name: string | null; server: string; tool_name: string; permission: Permission;
  status: "succeeded" | "failed" | "denied" | "timeout"; duration_ms: number; error: string | null; created_at: string;
}
export interface Finding {
  id: string; agent_name: string; kind: string; title: string; summary: string; data: Record<string, unknown>;
  confidence: number; limitations: string[]; evidence_ids: string[];
}
export interface ClaimAssessment {
  claim: string; verdict: "supported" | "partially_supported" | "not_supported" | "insufficient_data";
  checks: { name: string; result: string; passed: boolean | null; evidence_ids: string[] }[]; summary: string;
}
export interface Decision { decision: string; rationale: string; reviewer_name: string; decided_at: string }
export interface ScoreRow { factor: string; weight: number; score: number; weighted: number; source: "computed" | "ai_suggested" | "manual"; explanation: string }
export type OppStatus = "candidate" | "accepted" | "rejected" | "merged" | "in_experiment" | "deferred";
export interface Opportunity {
  id: string; title: string; problem_statement: string; status: OppStatus; score: number; scoring_method: "weighted" | "rice";
  score_breakdown: ScoreRow[]; evidence_confidence: number; evidence_quality: "high" | "medium" | "low";
  observed_facts: { statement: string; evidence_ids: string[] }[];
  hypotheses: { statement: string; status: string; needs: string }[];
  contradictions: { statement: string; evidence_ids: string[] }[];
  affected_segments: { segment: string; customers: number; share: number }[];
  scope: { unique_customers: number; total_records: number; duplicate_records_removed: number; arr_share: number | null; funnel_drop_pct: number | null };
  evidence_count: number; investigation_id: string | null; finding_ids: string[]; needs_review: boolean; rank_explanation: string;
  decision: Decision | null; created_at: string;
}
export interface LineageNode { id: string; type: "signal" | "evidence" | "finding" | "opportunity" | "decision" | "experiment"; label: string }
export interface OpportunityDetail extends Opportunity {
  evidence: Evidence[]; findings: Finding[]; lineage: { nodes: LineageNode[]; edges: { from: string; to: string }[] };
  decisions: { id: string; decision: string; rationale: string; reviewer_name: string; created_at: string }[];
  experiments: { id: string; title: string; status: string }[];
}
export interface InvestigationDetail extends InvestigationSummary {
  plan: { tasks: PlanTask[]; mode: "standard" | "claim_check" } | null;
  agent_runs: AgentRun[]; tool_executions: ToolExecution[]; findings: Finding[]; opportunities: Opportunity[];
  claim_assessment: ClaimAssessment | null; limitations: string[];
  gate: { passed: boolean; checks: { name: string; passed: boolean; detail: string }[] } | null;
  stats: { tool_calls: number; agents_completed: number; agents_total: number; opportunities: number; tokens_used: number; cost_usd: number };
  error: string | null;
}

export interface Metric { id: string; metric_name: string; kind: "primary" | "guardrail"; direction: "increase" | "decrease"; baseline: number | null; target: number | null; unit: string; description: string }
export type ApprovalStatus = "pending" | "approved" | "rejected" | "executed" | "failed" | "expired";
export interface Approval {
  id: string; action_type: string; permission: "write" | "sensitive_write" | "admin"; required_role: Role; status: ApprovalStatus;
  payload: Record<string, unknown>; payload_hash: string; requested_by: string; decided_by_name: string | null; decided_at: string | null;
  decision_note: string | null; executed_at: string | null; execution_result: Record<string, unknown> | null; experiment_id: string | null;
  expires_at: string; created_at: string;
}
export type ExpStatus = "drafting" | "awaiting_review" | "approved" | "rejected" | "running" | "completed" | "failed";
export interface ExperimentResult { id: string; collected_at: string; data: Record<string, unknown>; verdict: "success" | "failure" | "inconclusive" | "guardrail_breach"; evaluation: Record<string, unknown> }
export interface Experiment {
  id: string; opportunity_id: string; title: string; status: ExpStatus;
  problem_hypothesis: string; proposed_solution: string; hypothesis: string; control: string; variant: string; target_population: string; measurement_window_days: number;
  primary_metric: Metric | null; guardrail_metrics: Metric[];
  sample_size: { per_variant: number; total: number; baseline_rate: number; mde_relative: number; alpha: number; power: number; estimated_days: number | null } | null;
  risks: string[]; measurement_plan: Record<string, unknown>; success_criteria: Record<string, unknown>;
  validation: { passed: boolean; issues: string[] }; approval: Approval | null;
  external_ref: { provider: string; key: string; url: string } | null; results: ExperimentResult[]; created_at: string;
}

export interface AuditLog { id: string; actor_type: "user" | "agent" | "system"; actor_id: string; actor_name: string | null; action: string; target_type: string; target_id: string; details: Record<string, unknown>; created_at: string }
export interface ToolPermission { tool: string; server: string; permission: Permission; approval_required: boolean; agents_allowed: string[]; description: string }
export interface Member { user_id: string; email: string; name: string; role: Role }

export interface Gate { metric: string; layer: string; target: string; value: number | null; unit: "%" | "count" | "ms" | "usd"; passed: boolean | null; hard_invariant: boolean }
export interface EvalRun {
  id: string; status: "queued" | "running" | "completed" | "failed"; started_at: string; finished_at: string | null;
  summary: { total: number; passed: number; by_category: Record<string, { total: number; passed: number }>; gates: Gate[] } | null;
  scenario_results?: { id: string; category: string; passed: boolean; failures: string[] }[];
}
export interface EvaluationSummary {
  gates: Gate[]; live: { investigations: number; citation_validity: number | null; claim_support: number | null; avg_confidence: number | null }; latest_run: EvalRun | null;
}
export interface NorthStar {
  webpd: { week_start: string; count: number }[]; current_week: number;
  supporting: {
    time_to_first_investigation_s: number | null; investigations_per_workspace: number; evidence_backed_decision_rate: number | null;
    recommendation_acceptance_rate: number | null; experiment_conversion_rate: number | null; cost_per_investigation_usd: number | null; workflow_failure_rate: number | null;
  };
}

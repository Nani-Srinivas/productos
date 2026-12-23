"use client";
import { Suspense, use, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Finding, InvestigationDetail, InvestigationSummary } from "@/lib/types";
import { ago, dur, label, pct, sentence, usd } from "@/lib/format";
import { Badge, Button, ErrorBox, Loading, Panel, Status, Table, Tabs, td, useFail } from "@/components/ui";
import { Replay } from "@/components/replay";
import { ScoreBar } from "@/components/charts";
import { useToast } from "@/components/toast";

const AGENT_LABEL: Record<string, string> = {
  orchestrator: "Orchestrator", customer_voice: "Customer voice", analytics: "Product analytics", technical_context: "Technical context",
  market_intelligence: "Market intelligence", opportunity_experiment: "Opportunity & experiment", policy_gate: "Evidence & policy gate",
};
const VERDICT: Record<string, string> = {
  supported: "The claim is supported by the data.", partially_supported: "The claim is only partly supported.",
  not_supported: "The data does not support this claim.", insufficient_data: "There isn't enough data to confirm or refute this claim.",
};

export default function Page({ params }: { params: Promise<{ id: string }> }) {
  return <Suspense fallback={<Loading />}><InvestigationPage params={params} /></Suspense>;
}

function InvestigationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const [view, setView] = useState<"details" | "replay">(useSearchParams().get("view") === "replay" ? "replay" : "details");
  const { can } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const q = useQuery({
    queryKey: ["investigation", id], queryFn: () => get<InvestigationDetail>(`/investigations/${id}`),
    refetchInterval: (query) => { const s = query.state.data?.status; return s === "queued" || s === "running" ? 2000 : false; },
  });
  const resume = useMutation({
    mutationFn: () => post<InvestigationSummary>(`/investigations/${id}/resume`),
    onSuccess: () => { toast("Resuming from the last checkpoint."); qc.invalidateQueries({ queryKey: ["investigation", id] }); },
    onError: fail,
  });

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  const d = q.data;
  const active = d.status === "queued" || d.status === "running";
  const byAgent = d.findings.reduce<Record<string, Finding[]>>((a, f) => ((a[f.agent_name] ??= []).push(f), a), {});

  return (
    <>
      <Link href="/agents" className="text-[13px] text-ink-3 hover:text-ink">← All activity</Link>
      <header className="mb-6 mt-2 flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-3xl">
          <div className="mb-1 flex items-center gap-2"><Status value={d.status} />{d.plan && <Badge>{d.plan.mode === "claim_check" ? "claim check" : "standard investigation"}</Badge>}</div>
          <h1 className="display text-[28px] leading-tight">{d.question}</h1>
          <p className="mt-1 text-xs text-ink-3">Started {ago(d.created_at)} · {dur(d.duration_ms)} · <span className="num">{d.stats.tool_calls}</span> tool calls · <span className="num">{d.stats.agents_completed}/{d.stats.agents_total}</span> agents finished · {usd(d.stats.cost_usd)}</p>
        </div>
        {can("analyst") && (d.status === "failed" || d.status === "running") && <Button busy={resume.isPending} onClick={() => resume.mutate()}>Resume from checkpoint</Button>}
      </header>

      {active && <Panel className="mb-6"><Loading what={d.status === "queued" ? "Waiting for a worker" : "Agents are working"} /></Panel>}
      {!active && <Tabs value={view} onChange={setView} tabs={[{ id: "details", label: "Results and details" }, { id: "replay", label: "Replay the run" }]} />}
      {!active && view === "replay" ? <Replay d={d} /> : <>
      {d.error && <p className="mb-6 rounded-md bg-alarm-soft px-4 py-3 text-[13px] text-alarm" role="alert">{d.error}</p>}

      {d.claim_assessment && (
        <Panel title="Claim check" className="mb-6">
          <div className="mb-3 flex items-center gap-2"><Status value={d.claim_assessment.verdict} /><span className="text-[13.5px]">{VERDICT[d.claim_assessment.verdict]}</span></div>
          <blockquote className="display mb-3 border-l-2 border-rule pl-3 text-[16px] text-ink-2">“{d.claim_assessment.claim}”</blockquote>
          <p className="mb-3 text-[13px]">{d.claim_assessment.summary}</p>
          <ul className="flex flex-col gap-2">
            {d.claim_assessment.checks.map((c, i) => (
              <li key={i} className="flex items-start gap-2 text-[13px]">
                <Badge tone={c.passed === true ? "verified" : c.passed === false ? "alarm" : "neutral"}>{c.passed === true ? "holds" : c.passed === false ? "fails" : "unclear"}</Badge>
                <span><b>{sentence(c.name)}.</b> {c.result}</span>
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {d.opportunities.length > 0 && (
        <Panel title={`Opportunities found (${d.opportunities.length})`} className="mb-6" flush>
          <ul className="divide-y divide-rule-2">
            {d.opportunities.map((o) => (
              <li key={o.id} className="flex items-center justify-between gap-4 px-4 py-3">
                <div className="min-w-0"><Link href={`/opportunities/${o.id}`} className="display text-[17px] hover:text-signal">{o.title}</Link><p className="text-xs text-ink-3">{o.scope.unique_customers} customers · evidence quality {o.evidence_quality} ({pct(o.evidence_confidence)})</p></div>
                <ScoreBar value={o.score} />
              </li>
            ))}
          </ul>
        </Panel>
      )}

      {d.limitations.length > 0 && (
        <Panel title="What this investigation could not establish" className="mb-6 border-caution/40">
          <ul className="list-disc pl-5 text-[13px]">{d.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>
        </Panel>
      )}

      <div className="mb-6 grid gap-6 lg:grid-cols-[1.4fr_1fr]">
        <Panel title="Agents" flush>
          <ul className="divide-y divide-rule-2">
            {d.agent_runs.map((r) => (
              <li key={r.id} className="px-4 py-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2"><h3 className="text-[13.5px] font-semibold">{AGENT_LABEL[r.agent_name] ?? label(r.agent_name)}</h3><Status value={r.status} /></div>
                  <span className="num text-xs text-ink-3">{dur(r.duration_ms)} · {r.tool_calls} {r.tool_calls === 1 ? "call" : "calls"}{r.confidence !== null && ` · ${pct(r.confidence)} confidence`}</span>
                </div>
                {r.summary && <p className="mt-1 text-[13px] text-ink-2">{r.summary}</p>}
                {r.limitations.length > 0 && <ul className="mt-1 list-disc pl-5 text-xs text-caution">{r.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>}
                {(byAgent[r.agent_name] ?? []).length > 0 && (
                  <ul className="mt-2 flex flex-col gap-1.5 border-l-2 border-rule-2 pl-3">
                    {byAgent[r.agent_name].map((f) => <li key={f.id} className="text-[13px]"><b>{f.title}.</b> <span className="text-ink-2">{f.summary}</span> <span className="num text-xs text-ink-3">{f.evidence_ids.length} cited · {pct(f.confidence)}</span></li>)}
                  </ul>
                )}
              </li>
            ))}
            {d.agent_runs.length === 0 && <li className="px-4 py-6 text-[13px] text-ink-3">No agents have started.</li>}
          </ul>
        </Panel>

        <div className="flex flex-col gap-6">
          {d.plan && (
            <Panel title="Plan">
              <ol className="flex flex-col gap-2 text-[13px]">
                {d.plan.tasks.map((t) => <li key={t.task_id}><b>{AGENT_LABEL[t.agent] ?? label(t.agent)}.</b> <span className="text-ink-2">{t.objective}</span>{t.depends_on.length > 0 && <span className="text-xs text-ink-3"> (after {t.depends_on.join(", ")})</span>}</li>)}
              </ol>
            </Panel>
          )}
          {d.gate && (
            <Panel title="Evidence and policy gate" action={<Status value={d.gate.passed ? "passed" : "failed"} />}>
              <p className="mb-2 text-xs text-ink-3">An independent check that runs before anything is shown as a finding.</p>
              <ul className="flex flex-col gap-1.5 text-[13px]">
                {d.gate.checks.map((c) => <li key={c.name} className="flex items-start gap-2"><Badge tone={c.passed ? "verified" : "alarm"}>{c.passed ? "pass" : "fail"}</Badge><span><b>{sentence(c.name)}.</b> <span className="text-ink-2">{c.detail}</span></span></li>)}
              </ul>
            </Panel>
          )}
        </div>
      </div>

      <Panel title={`Tool calls (${d.tool_executions.length})`} flush>
        <Table head={["Tool", "Agent", "Permission", "Result", "Time"]}>
          {d.tool_executions.map((t) => (
            <tr key={t.id}>
              <td className={td}><span className="num">{t.server}.{t.tool_name}</span>{t.error && <p className="mt-0.5 text-xs text-alarm">{t.error}</p>}</td>
              <td className={td}>{t.agent_name ? AGENT_LABEL[t.agent_name] ?? label(t.agent_name) : "—"}</td>
              <td className={td}><Badge tone={t.permission === "read" || t.permission === "analyze" ? "neutral" : "caution"}>{t.permission.replace("_", " ")}</Badge></td>
              <td className={td}><Status value={t.status} /></td>
              <td className={`${td} num`}>{dur(t.duration_ms)}</td>
            </tr>
          ))}
        </Table>
      </Panel>
    </>}
    </>
  );
}

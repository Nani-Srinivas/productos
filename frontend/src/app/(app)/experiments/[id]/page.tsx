"use client";
import { use, useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, get, patch, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Experiment } from "@/lib/types";
import { ago, pct, sentence, when } from "@/lib/format";
import { Badge, Button, Confirm, ErrorBox, Field, Input, Json, KV, Loading, Modal, Panel, Status, Textarea, useFail } from "@/components/ui";
import { ApprovalCard } from "@/components/approvals";
import { useToast } from "@/components/toast";

export default function ExperimentPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { can } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const q = useQuery({
    queryKey: ["experiment", id], queryFn: () => get<Experiment>(`/experiments/${id}`),
    refetchInterval: (query) => (query.state.data?.status === "drafting" ? 2500 : false),
  });
  const [modal, setModal] = useState<"edit" | "review" | "results" | null>(null);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["experiment", id] }); qc.invalidateQueries({ queryKey: ["experiments"] }); qc.invalidateQueries({ queryKey: ["approvals"] }); qc.invalidateQueries({ queryKey: ["overview"] }); };
  const collect = useMutation({
    mutationFn: () => post<Experiment>(`/experiments/${id}/results/collect`),
    onSuccess: () => { toast("Results collected from analytics."); refresh(); },
    onError: (e) => (e instanceof ApiError && e.status === 409 ? toast("No exposure or conversion events found in analytics. Enter the results by hand instead.", "error") : fail(e)),
  });

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  const e = q.data;
  const latest = e.results.at(0);

  return (
    <>
      <Link href="/experiments" className="text-[13px] text-ink-3 hover:text-ink">← All experiments</Link>
      <header className="mb-6 mt-2 flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-3xl">
          <div className="mb-1 flex items-center gap-2"><Status value={e.status} />{e.external_ref && <a href={e.external_ref.url} target="_blank" rel="noreferrer" className="num text-xs text-signal underline">{e.external_ref.provider} {e.external_ref.key}</a>}</div>
          <h1 className="display text-[30px] leading-tight">{e.title}</h1>
          <p className="mt-1 text-xs"><Link className="text-signal underline" href={`/opportunities/${e.opportunity_id}`}>View the opportunity this tests</Link></p>
        </div>
        {can("pm") && (
          <div className="flex flex-wrap gap-2">
            {e.status === "awaiting_review" && <><Button onClick={() => setModal("edit")}>Edit plan</Button><Button variant="primary" onClick={() => setModal("review")}>Review plan</Button></>}
            {e.status === "running" && <><Button busy={collect.isPending} onClick={() => collect.mutate()}>Collect results from analytics</Button><Button variant="primary" onClick={() => setModal("results")}>Enter results</Button></>}
          </div>
        )}
      </header>

      {e.status === "drafting" && <Panel className="mb-6"><Loading what="Drafting the plan from the evidence" /></Panel>}
      {e.status === "failed" && <p className="mb-6 rounded-md bg-alarm-soft px-4 py-3 text-[13px] text-alarm">Drafting failed. Go back to the opportunity and draft again.</p>}
      {e.status === "approved" && e.approval?.status === "pending" && <p className="mb-6 rounded-md bg-caution-soft px-4 py-3 text-[13px] text-caution">Plan approved. The tracking issue has not been created yet. It is waiting on the approval below.</p>}

      {e.status !== "drafting" && (
        <div className="grid gap-6 lg:grid-cols-[1.5fr_1fr]">
          <div className="flex min-w-0 flex-col gap-6">
            <Panel title="Plan">
              <dl className="grid gap-4 sm:grid-cols-2">
                <div className="sm:col-span-2"><KV k="Hypothesis"><span className="display text-[17px] leading-snug">{e.hypothesis}</span></KV></div>
                <KV k="Problem">{e.problem_hypothesis}</KV><KV k="Proposed solution">{e.proposed_solution}</KV>
                <KV k="Control">{e.control}</KV><KV k="Variant">{e.variant}</KV>
                <KV k="Target population">{e.target_population}</KV><KV k="Measurement window">{e.measurement_window_days} days</KV>
              </dl>
            </Panel>
            <Panel title="Success is defined before the test runs">
              {e.primary_metric ? (
                <div className="text-[13px]">
                  <p><b>{e.primary_metric.metric_name}</b> should {e.primary_metric.direction} from <span className="num">{e.primary_metric.baseline ?? "?"}{e.primary_metric.unit}</span> to <span className="num">{e.primary_metric.target ?? "?"}{e.primary_metric.unit}</span>.</p>
                  <p className="mt-1 text-ink-2">{e.primary_metric.description}</p>
                </div>
              ) : <p className="text-[13px] text-ink-3">No primary metric defined.</p>}
              {e.guardrail_metrics.length > 0 && (
                <div className="mt-4"><h3 className="mb-1.5 text-[13px] font-semibold">Guardrails</h3>
                  <ul className="flex flex-col gap-1 text-[13px]">{e.guardrail_metrics.map((g) => <li key={g.id}>{g.metric_name} <span className="text-ink-3">must not {g.direction === "decrease" ? "worsen" : "drop"} (baseline <span className="num">{g.baseline ?? "?"}{g.unit}</span>)</span></li>)}</ul>
                </div>
              )}
              {e.risks.length > 0 && <div className="mt-4"><h3 className="mb-1.5 text-[13px] font-semibold">Risks</h3><ul className="list-disc pl-5 text-[13px]">{e.risks.map((r, i) => <li key={i}>{r}</li>)}</ul></div>}
            </Panel>
            {e.results.length > 0 && (
              <Panel title="Results">
                <ul className="flex flex-col gap-4">
                  {e.results.map((r) => (
                    <li key={r.id}>
                      <div className="mb-1.5 flex items-center gap-2"><Status value={r.verdict} /><span className="text-xs text-ink-3">{when(r.collected_at)}</span></div>
                      <Json value={r.evaluation} />
                    </li>
                  ))}
                </ul>
                {latest?.verdict === "inconclusive" && <p className="mt-3 text-[13px] text-ink-2">Inconclusive means the data can't separate the variants from chance. Keep the test running or add more traffic before deciding.</p>}
              </Panel>
            )}
          </div>

          <div className="flex min-w-0 flex-col gap-6">
            <Panel title="Plan checks">
              <p className="mb-2 flex items-center gap-2 text-[13px]">{e.validation.passed ? <Badge tone="verified">passed</Badge> : <Badge tone="alarm">issues found</Badge>}</p>
              {e.validation.issues.length > 0 && <ul className="list-disc pl-5 text-[13px] text-alarm">{e.validation.issues.map((i, k) => <li key={k}>{i}</li>)}</ul>}
            </Panel>
            {e.sample_size && (
              <Panel title="How much traffic you need">
                <dl className="grid grid-cols-2 gap-3 text-[13px]">
                  <KV k="Per variant"><span className="num text-lg">{e.sample_size.per_variant.toLocaleString()}</span></KV>
                  <KV k="Total"><span className="num text-lg">{e.sample_size.total.toLocaleString()}</span></KV>
                  <KV k="Baseline rate"><span className="num">{pct(e.sample_size.baseline_rate, 1)}</span></KV>
                  <KV k="Smallest lift detected"><span className="num">{pct(e.sample_size.mde_relative)}</span></KV>
                  <KV k="Significance / power"><span className="num">{e.sample_size.alpha} / {e.sample_size.power}</span></KV>
                  <KV k="Estimated duration"><span className="num">{e.sample_size.estimated_days ? `${e.sample_size.estimated_days} days` : "unknown"}</span></KV>
                </dl>
              </Panel>
            )}
            {e.approval ? <ApprovalCard a={e.approval} /> : e.status === "awaiting_review" && <Panel><p className="text-[13px] text-ink-2">Approving this plan creates a request to open a tracking issue. Nothing is sent until you approve that request too.</p></Panel>}
          </div>
        </div>
      )}

      {modal === "edit" && <EditModal e={e} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
      {modal === "review" && <ReviewModal e={e} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
      {modal === "results" && <ResultsModal e={e} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
    </>
  );
}

function EditModal({ e, onClose, onDone }: { e: Experiment; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const [v, setV] = useState({ title: e.title, problem_hypothesis: e.problem_hypothesis, proposed_solution: e.proposed_solution, hypothesis: e.hypothesis, control: e.control, variant: e.variant, target_population: e.target_population, measurement_window_days: String(e.measurement_window_days), risks: e.risks.join("\n"), metric_name: e.primary_metric?.metric_name ?? "", baseline: e.primary_metric?.baseline?.toString() ?? "", target: e.primary_metric?.target?.toString() ?? "" });
  const set = (k: keyof typeof v) => (ev: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setV({ ...v, [k]: ev.target.value });
  const m = useMutation({
    mutationFn: () => patch<Experiment>(`/experiments/${e.id}`, {
      title: v.title, problem_hypothesis: v.problem_hypothesis, proposed_solution: v.proposed_solution, hypothesis: v.hypothesis, control: v.control, variant: v.variant, target_population: v.target_population,
      measurement_window_days: Number(v.measurement_window_days), risks: v.risks.split("\n").map((x) => x.trim()).filter(Boolean),
      ...(e.primary_metric ? { primary_metric: { metric_name: v.metric_name, baseline: v.baseline === "" ? null : Number(v.baseline), target: v.target === "" ? null : Number(v.target) } } : {}),
    }),
    onSuccess: (r) => { toast(r.validation.passed ? "Plan saved. All checks pass." : "Plan saved. Some checks still fail."); onDone(); },
    onError: fail,
  });
  return (
    <Modal title="Edit plan" wide onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} onClick={() => m.mutate()}>Save and re-check</Button></>}>
      <Field label="Title"><Input value={v.title} onChange={set("title")} /></Field>
      <Field label="Hypothesis"><Textarea value={v.hypothesis} onChange={set("hypothesis")} /></Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Problem"><Textarea value={v.problem_hypothesis} onChange={set("problem_hypothesis")} /></Field>
        <Field label="Proposed solution"><Textarea value={v.proposed_solution} onChange={set("proposed_solution")} /></Field>
        <Field label="Control"><Textarea value={v.control} onChange={set("control")} /></Field>
        <Field label="Variant"><Textarea value={v.variant} onChange={set("variant")} /></Field>
        <Field label="Target population"><Input value={v.target_population} onChange={set("target_population")} /></Field>
        <Field label="Measurement window (days)"><Input type="number" min={1} value={v.measurement_window_days} onChange={set("measurement_window_days")} /></Field>
      </div>
      {e.primary_metric && (
        <div className="grid gap-4 sm:grid-cols-3">
          <Field label="Primary metric"><Input value={v.metric_name} onChange={set("metric_name")} /></Field>
          <Field label={`Baseline (${e.primary_metric.unit})`} hint="Changing it recalculates the sample size."><Input type="number" step="any" value={v.baseline} onChange={set("baseline")} /></Field>
          <Field label={`Target (${e.primary_metric.unit})`}><Input type="number" step="any" value={v.target} onChange={set("target")} /></Field>
        </div>
      )}
      <Field label="Risks" hint="One per line."><Textarea value={v.risks} onChange={set("risks")} /></Field>
    </Modal>
  );
}

function ReviewModal({ e, onClose, onDone }: { e: Experiment; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const [note, setNote] = useState(""); const [ack, setAck] = useState(false);
  const m = useMutation({
    mutationFn: (decision: "approve" | "reject") => post<Experiment>(`/experiments/${e.id}/review`, { decision, note: note || undefined, acknowledge_issues: ack }),
    onSuccess: (r) => { toast(r.status === "approved" ? "Plan approved. A request to create the tracking issue is waiting in Approvals." : "Plan rejected."); onDone(); },
    onError: fail,
  });
  const bad = !e.validation.passed;
  return (
    <Modal title="Review this plan" onClose={onClose} footer={<><Button variant="danger" busy={m.isPending} onClick={() => m.mutate("reject")}>Reject plan</Button><Button variant="primary" busy={m.isPending} disabled={bad && !ack} onClick={() => m.mutate("approve")}>Approve plan</Button></>}>
      {bad ? (
        <div className="rounded-md bg-alarm-soft px-3 py-2 text-[13px] text-alarm"><p className="font-medium">The plan has open issues:</p><ul className="mt-1 list-disc pl-5">{e.validation.issues.map((i, k) => <li key={k}>{i}</li>)}</ul>
          <label className="mt-3 flex items-start gap-2 text-ink"><input type="checkbox" checked={ack} onChange={(ev) => setAck(ev.target.checked)} className="mt-0.5 accent-[var(--color-signal)]" />I understand these issues and want to approve anyway.</label></div>
      ) : <p className="text-[13px] text-ink-2">All plan checks pass. Approving does not write anywhere yet. It creates a request that still needs approval.</p>}
      <Field label="Note"><Textarea value={note} onChange={(ev) => setNote(ev.target.value)} /></Field>
    </Modal>
  );
}

function ResultsModal({ e, onClose, onDone }: { e: Experiment; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const [n, setN] = useState({ cu: "", cc: "", vu: "", vc: "" });
  const [g, setG] = useState<Record<string, { control: string; variant: string }>>(Object.fromEntries(e.guardrail_metrics.map((x) => [x.metric_name, { control: "", variant: "" }])));
  const num = (s: string) => Number(s);
  const valid = [n.cu, n.cc, n.vu, n.vc].every((x) => x !== "" && num(x) >= 0) && num(n.cu) > 0 && num(n.vu) > 0 && num(n.cc) <= num(n.cu) && num(n.vc) <= num(n.vu);
  const m = useMutation({
    mutationFn: () => {
      const guardrails = Object.fromEntries(Object.entries(g).filter(([, x]) => x.control !== "" && x.variant !== "").map(([k, x]) => [k, { control: num(x.control), variant: num(x.variant) }]));
      return post<Experiment>(`/experiments/${e.id}/results`, { variants: { control: { users: num(n.cu), conversions: num(n.cc) }, variant: { users: num(n.vu), conversions: num(n.vc) } }, guardrails: Object.keys(guardrails).length ? guardrails : undefined });
    },
    onSuccess: (r) => { toast(`Evaluated against the success criteria: ${sentence(r.results[0]?.verdict ?? "done")}.`); onDone(); },
    onError: fail,
  });
  return (
    <Modal title="Enter results" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!valid} onClick={() => m.mutate()}>Evaluate</Button></>}>
      <p className="text-[13px] text-ink-2">Results are judged against the success criteria fixed before the test. Conversions can't exceed users.</p>
      <div className="grid grid-cols-2 gap-4">
        <Field label="Control users"><Input type="number" min={1} value={n.cu} onChange={(ev) => setN({ ...n, cu: ev.target.value })} /></Field>
        <Field label="Control conversions"><Input type="number" min={0} value={n.cc} onChange={(ev) => setN({ ...n, cc: ev.target.value })} /></Field>
        <Field label="Variant users"><Input type="number" min={1} value={n.vu} onChange={(ev) => setN({ ...n, vu: ev.target.value })} /></Field>
        <Field label="Variant conversions"><Input type="number" min={0} value={n.vc} onChange={(ev) => setN({ ...n, vc: ev.target.value })} /></Field>
      </div>
      {e.guardrail_metrics.length > 0 && <h3 className="text-[13px] font-semibold">Guardrail values</h3>}
      {e.guardrail_metrics.map((x) => (
        <div key={x.id} className="grid grid-cols-2 gap-4">
          <Field label={`${x.metric_name}: control`}><Input type="number" step="any" value={g[x.metric_name]?.control ?? ""} onChange={(ev) => setG({ ...g, [x.metric_name]: { ...g[x.metric_name], control: ev.target.value } })} /></Field>
          <Field label="Variant"><Input type="number" step="any" value={g[x.metric_name]?.variant ?? ""} onChange={(ev) => setG({ ...g, [x.metric_name]: { ...g[x.metric_name], variant: ev.target.value } })} /></Field>
        </div>
      ))}
    </Modal>
  );
}

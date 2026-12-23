"use client";
import { use, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post, put } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Experiment, Opportunity, OpportunityDetail } from "@/lib/types";
import { ago, pct, sentence, when } from "@/lib/format";
import { Badge, Button, cx, ErrorBox, Field, Input, Loading, Meter, Modal, Panel, Select, Status, Textarea, useFail } from "@/components/ui";
import { Cite } from "@/components/evidence";
import { Lineage } from "@/components/lineage";
import { useToast } from "@/components/toast";

const EDITABLE = ["customer_impact", "business_impact", "strategic_alignment", "reach", "implementation_feasibility"] as const;

export default function OpportunityPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  const { can } = useAuth();
  const router = useRouter();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const q = useQuery({ queryKey: ["opportunity", id], queryFn: () => get<OpportunityDetail>(`/opportunities/${id}`) });
  const [modal, setModal] = useState<"decide" | "score" | "split" | null>(null);
  const [allEv, setAllEv] = useState(false);
  const refresh = () => { qc.invalidateQueries({ queryKey: ["opportunity", id] }); qc.invalidateQueries({ queryKey: ["opportunities"] }); qc.invalidateQueries({ queryKey: ["overview"] }); };

  const draft = useMutation({
    mutationFn: () => post<Experiment>(`/opportunities/${id}/experiments`),
    onSuccess: (e) => { toast("Drafting the experiment plan. It will wait for your review."); refresh(); router.push(`/experiments/${e.id}`); },
    onError: fail,
  });

  if (q.isPending) return <Loading />;
  if (q.isError) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  const o = q.data;
  const pool = o.evidence;

  return (
    <>
      <Link href="/opportunities" className="text-[13px] text-ink-3 hover:text-ink">← All opportunities</Link>
      <header className="mb-6 mt-2 flex flex-wrap items-start justify-between gap-4">
        <div className="max-w-3xl">
          <div className="mb-1 flex flex-wrap items-center gap-2"><Status value={o.status} />{o.needs_review && <Badge tone="caution">needs review</Badge>}<Badge>{o.scoring_method === "rice" ? "RICE" : "weighted"} score</Badge></div>
          <h1 className="display text-[32px] leading-tight">{o.title}</h1>
          <p className="mt-2 text-[14.5px] text-ink-2">{o.problem_statement}</p>
        </div>
        <div className="flex flex-col items-end gap-2">
          <div className="text-right"><div className="num text-[40px] font-medium leading-none">{o.score.toFixed(1)}</div><div className="text-xs text-ink-3">score out of 100</div></div>
          {can("pm") && (
            <div className="flex flex-wrap justify-end gap-2">
              {(o.status === "candidate" || o.status === "deferred") && <Button variant="primary" onClick={() => setModal("decide")}>Make a decision</Button>}
              {o.status === "accepted" && <Button variant="primary" busy={draft.isPending} onClick={() => draft.mutate()}>Draft an experiment</Button>}
              <Button onClick={() => setModal("score")}>Adjust scoring</Button>
              <Button onClick={() => setModal("split")} disabled={o.evidence.length < 2}>Split</Button>
            </div>
          )}
        </div>
      </header>

      {o.decision && (
        <div className={cx("mb-6 rounded-md border px-4 py-3 text-[13px]", o.decision.decision === "accept" ? "border-verified/30 bg-verified-soft" : "border-rule bg-surface")}>
          <b>{({ accept: "Accepted", reject: "Rejected", defer: "Deferred" } as Record<string, string>)[o.decision.decision] ?? sentence(o.decision.decision)}</b> by {o.decision.reviewer_name}, {ago(o.decision.decided_at)}. <span className="text-ink-2">“{o.decision.rationale}”</span>
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[1.6fr_1fr]">
        <div className="flex min-w-0 flex-col gap-6">
          <Panel title="What we observed">
            <p className="mb-3 text-xs text-ink-3">Each statement links to the customer evidence behind it.</p>
            <ul className="flex flex-col gap-2.5">
              {o.observed_facts.length === 0 && <li className="text-[13px] text-ink-3">No verified observations.</li>}
              {o.observed_facts.map((f, i) => <li key={i} className="text-[14px] leading-relaxed">{f.statement}<Cite ids={f.evidence_ids} pool={pool} /></li>)}
            </ul>
          </Panel>

          <Panel title="Hypotheses, not yet validated">
            <ul className="flex flex-col gap-3">
              {o.hypotheses.length === 0 && <li className="text-[13px] text-ink-3">None proposed.</li>}
              {o.hypotheses.map((h, i) => (
                <li key={i} className="text-[14px]"><Badge tone="caution" className="mr-2">unvalidated</Badge>{h.statement}<p className="mt-1 text-xs text-ink-3">To confirm: {h.needs}</p></li>
              ))}
            </ul>
          </Panel>

          {o.contradictions.length > 0 && (
            <Panel title="What argues against it" className="border-caution/40">
              <ul className="flex flex-col gap-2.5">{o.contradictions.map((c, i) => <li key={i} className="text-[14px]">{c.statement}<Cite ids={c.evidence_ids} pool={pool} /></li>)}</ul>
            </Panel>
          )}

          <Panel title="Where it came from">
            <Lineage nodes={o.lineage.nodes} edges={o.lineage.edges} />
          </Panel>

          <Panel title={`Evidence (${o.evidence.length})`} flush>
            <ul className="divide-y divide-rule-2">
              {(allEv ? o.evidence : o.evidence.slice(0, 10)).map((e, i) => (
                <li key={e.id} className="flex gap-3 px-4 py-2.5 text-[13px]">
                  <span className="num w-6 shrink-0 text-ink-3">e{i + 1}</span>
                  <div className="min-w-0 flex-1"><p>{e.excerpt}</p><p className="mt-0.5 text-xs text-ink-3">{e.source_type.replace(/_/g, " ")} · {when(e.source_timestamp)}</p></div>
                  <Status value={e.verification_status} />
                </li>
              ))}
            </ul>
            {o.evidence.length > 10 && <button onClick={() => setAllEv(!allEv)} className="w-full border-t border-rule-2 px-4 py-2.5 text-left text-[13px] text-signal hover:bg-paper">{allEv ? "Show fewer" : `Show all ${o.evidence.length}`}</button>}
          </Panel>
        </div>

        <div className="flex min-w-0 flex-col gap-6">
          <Panel title="Why it ranks here">
            <p className="mb-3 text-[13px] text-ink-2">{o.rank_explanation}</p>
            <ul className="flex flex-col gap-3">
              {o.score_breakdown.map((r) => (
                <li key={r.factor}>
                  <div className="flex items-baseline justify-between text-[13px]"><span>{sentence(r.factor)}</span><span className="num">{r.score.toFixed(0)} <span className="text-ink-3">× {r.weight}</span></span></div>
                  <Meter value={r.score / 100} tone={r.source === "manual" ? "caution" : "signal"} />
                  <p className="mt-1 flex items-start gap-1.5 text-xs text-ink-3"><Badge tone={r.source === "manual" ? "caution" : r.source === "ai_suggested" ? "neutral" : "signal"}>{r.source.replace("_", " ")}</Badge>{r.explanation}</p>
                </li>
              ))}
            </ul>
          </Panel>

          <Panel title="Who is affected">
            <dl className="mb-3 grid grid-cols-2 gap-3 text-[13px]">
              <div><dt className="text-xs text-ink-3">Customers</dt><dd className="num text-lg">{o.scope.unique_customers}</dd></div>
              <div><dt className="text-xs text-ink-3">Records</dt><dd className="num text-lg">{o.scope.total_records}</dd></div>
              <div><dt className="text-xs text-ink-3">Duplicates removed</dt><dd className="num text-lg">{o.scope.duplicate_records_removed}</dd></div>
              <div><dt className="text-xs text-ink-3">Share of ARR</dt><dd className="num text-lg">{o.scope.arr_share === null ? "—" : pct(o.scope.arr_share)}</dd></div>
            </dl>
            <ul className="flex flex-col gap-1.5 text-[13px]">{o.affected_segments.map((s) => <li key={s.segment} className="flex justify-between"><span>{s.segment}</span><span className="num text-ink-2">{s.customers} · {pct(s.share)}</span></li>)}</ul>
          </Panel>

          <Panel title="Decisions and experiments">
            {o.decisions.length === 0 && o.experiments.length === 0 && <p className="text-[13px] text-ink-3">Nothing decided yet.</p>}
            <ul className="flex flex-col gap-2.5 text-[13px]">
              {o.decisions.map((d) => <li key={d.id}><Status value={d.decision} /> <span className="text-ink-2">{d.reviewer_name}, {ago(d.created_at)}</span><p className="mt-0.5">{d.rationale}</p></li>)}
              {o.experiments.map((e) => <li key={e.id}><Badge tone="signal">experiment</Badge> <Link className="text-signal underline" href={`/experiments/${e.id}`}>{e.title}</Link> <Status value={e.status} /></li>)}
            </ul>
          </Panel>
        </div>
      </div>

      {modal === "decide" && <DecideModal o={o} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
      {modal === "score" && <ScoreModal o={o} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); }} />}
      {modal === "split" && <SplitModal o={o} onClose={() => setModal(null)} onDone={() => { setModal(null); refresh(); router.push("/opportunities"); }} />}
    </>
  );
}

function DecideModal({ o, onClose, onDone }: { o: OpportunityDetail; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const [d, setD] = useState<"accept" | "reject" | "defer">("accept"); const [why, setWhy] = useState("");
  const m = useMutation({ mutationFn: () => post<Opportunity>(`/opportunities/${o.id}/decision`, { decision: d, rationale: why }), onSuccess: () => { toast(`Recorded: ${d}.`); onDone(); }, onError: fail });
  return (
    <Modal title="Make a decision" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={why.trim().length < 3} onClick={() => m.mutate()}>Record decision</Button></>}>
      <Field label="Decision"><Select value={d} onChange={(e) => setD(e.target.value as typeof d)}><option value="accept">Accept: worth testing</option><option value="defer">Defer: not now</option><option value="reject">Reject: won't pursue</option></Select></Field>
      <Field label="Rationale" hint="Required. Saved with your name on the audit trail."><Textarea value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
      {o.evidence_quality === "low" && <p className="rounded-md bg-caution-soft px-3 py-2 text-[13px] text-caution">Evidence quality is low. This decision won't count toward evidence-backed decisions.</p>}
    </Modal>
  );
}

function ScoreModal({ o, onClose, onDone }: { o: OpportunityDetail; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const cur = Object.fromEntries(o.score_breakdown.map((r) => [r.factor, r.score]));
  const [v, setV] = useState<Record<string, number>>(Object.fromEntries(EDITABLE.map((k) => [k, Math.round(cur[k] ?? 50)])));
  const [note, setNote] = useState("");
  const m = useMutation({
    mutationFn: () => {
      const inputs = Object.fromEntries(EDITABLE.filter((k) => v[k] !== Math.round(cur[k] ?? 50)).map((k) => [k, v[k]]));
      return put<Opportunity>(`/opportunities/${o.id}/score-inputs`, { inputs, note: note || undefined });
    },
    onSuccess: () => { toast("Score recalculated. Changed factors are marked manual."); onDone(); },
    onError: fail,
  });
  const changed = EDITABLE.some((k) => v[k] !== Math.round(cur[k] ?? 50));
  return (
    <Modal title="Adjust scoring inputs" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!changed} onClick={() => m.mutate()}>Recalculate</Button></>}>
      <p className="text-[13px] text-ink-2">Evidence confidence is computed from the evidence and can't be edited. Anything you change is labelled manual.</p>
      {EDITABLE.map((k) => (
        <Field key={k} label={sentence(k)}>
          <div className="flex items-center gap-3"><input type="range" min={0} max={100} value={v[k]} onChange={(e) => setV({ ...v, [k]: Number(e.target.value) })} className="flex-1 accent-[var(--color-signal)]" /><span className="num w-8 text-right">{v[k]}</span></div>
        </Field>
      ))}
      <Field label="Note"><Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="Why you changed it" /></Field>
    </Modal>
  );
}

function SplitModal({ o, onClose, onDone }: { o: OpportunityDetail; onClose: () => void; onDone: () => void }) {
  const toast = useToast(); const fail = useFail();
  const [titles, setTitles] = useState(["", ""]);
  const [assign, setAssign] = useState<Record<string, number>>(() => Object.fromEntries(o.evidence.map((e, i) => [e.id, i % 2])));
  const m = useMutation({
    mutationFn: () => post<Opportunity[]>(`/opportunities/${o.id}/split`, { groups: titles.map((title, g) => ({ title, evidence_ids: o.evidence.filter((e) => assign[e.id] === g).map((e) => e.id) })) }),
    onSuccess: () => { toast("Split into separate opportunities."); onDone(); }, onError: fail,
  });
  const ok = titles.every((t) => t.trim()) && titles.every((_, g) => o.evidence.some((e) => assign[e.id] === g));
  return (
    <Modal title="Split opportunity" wide onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!ok} onClick={() => m.mutate()}>Split</Button></>}>
      <p className="text-[13px] text-ink-2">Every evidence item goes to exactly one group. The original is hidden as merged.</p>
      <div className="grid gap-3 sm:grid-cols-2">{titles.map((t, g) => <Field key={g} label={`Group ${g + 1} title`}><Input value={t} onChange={(e) => setTitles(titles.map((x, i) => (i === g ? e.target.value : x)))} /></Field>)}</div>
      <ul className="max-h-72 divide-y divide-rule-2 overflow-y-auto rounded-md border border-rule">
        {o.evidence.map((e, i) => (
          <li key={e.id} className="flex items-start gap-3 px-3 py-2 text-[13px]">
            <span className="num w-6 text-ink-3">e{i + 1}</span><span className="flex-1">{e.excerpt}</span>
            <Select className="w-24" value={assign[e.id]} onChange={(ev) => setAssign({ ...assign, [e.id]: Number(ev.target.value) })} aria-label={`Group for evidence ${i + 1}`}><option value={0}>Group 1</option><option value={1}>Group 2</option></Select>
          </li>
        ))}
      </ul>
    </Modal>
  );
}

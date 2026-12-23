"use client";
import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Opportunity } from "@/lib/types";
import { Badge, Button, cx, Empty, ErrorBox, Field, Input, Loading, Modal, PageHeader, Panel, Select, Status, Textarea, useFail } from "@/components/ui";
import { ScoreBar } from "@/components/charts";
import { useToast } from "@/components/toast";
import { pct } from "@/lib/format";

export default function Page() { return <Suspense fallback={<Loading />}><Opportunities /></Suspense>; }

function Opportunities() {
  const { workspaceId, can } = useAuth();
  const params = useSearchParams();
  const router = useRouter();
  const [status, setStatus] = useState(params.get("status") ?? "");
  const [sort, setSort] = useState<"score" | "created">("score");
  const [picked, setPicked] = useState<string[]>([]);
  const [modal, setModal] = useState<"compare" | "merge" | null>(null);

  const q = useQuery({
    queryKey: ["opportunities", workspaceId, status, sort],
    queryFn: () => get<Opportunity[]>("/opportunities", { workspace_id: workspaceId, status, sort }),
    enabled: !!workspaceId,
  });
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const rows = (q.data ?? []).filter((o) => o.status !== "merged" || status === "merged");

  return (
    <>
      <PageHeader title="Opportunities" intro="Ranked by a score you can read factor by factor. Each one lists what was observed, what is only a hypothesis, and what contradicts it."
        actions={<>
          <Select value={status} onChange={(e) => { setStatus(e.target.value); router.replace(e.target.value ? `/opportunities?status=${e.target.value}` : "/opportunities"); }} aria-label="Status" className="w-40">
            <option value="">All statuses</option>
            {["candidate", "accepted", "in_experiment", "deferred", "rejected"].map((s) => <option key={s} value={s}>{s.replace("_", " ")}</option>)}
          </Select>
          <Select value={sort} onChange={(e) => setSort(e.target.value as "score" | "created")} aria-label="Sort" className="w-36"><option value="score">Highest score</option><option value="created">Newest</option></Select>
        </>} />

      {picked.length > 0 && (
        <div className="sticky top-2 z-10 mb-3 flex items-center justify-between gap-3 rounded-md border border-signal/30 bg-signal-soft px-4 py-2">
          <span className="text-[13px]">{picked.length} selected</span>
          <div className="flex gap-2">
            <Button small disabled={picked.length < 2 || picked.length > 4} onClick={() => setModal("compare")}>Compare</Button>
            {can("pm") && <Button small disabled={picked.length < 2} onClick={() => setModal("merge")}>Merge</Button>}
            <Button small variant="ghost" onClick={() => setPicked([])}>Clear</Button>
          </div>
        </div>
      )}

      <Panel flush>
        {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : rows.length === 0 ? (
          <Empty title="No opportunities yet" action={<Link href="/overview" className="text-[13px] text-signal underline">Start an investigation</Link>}>
            Opportunities are created when an investigation finds a problem that several customers share.
          </Empty>
        ) : (
          <ul className="divide-y divide-rule-2">
            {rows.map((o, i) => (
              <li key={o.id} className="flex gap-3 px-4 py-3.5 hover:bg-paper">
                <input type="checkbox" checked={picked.includes(o.id)} onChange={() => toggle(o.id)} aria-label={`Select ${o.title}`} className="mt-1.5 size-4 accent-[var(--color-signal)]" />
                <span className="num mt-1 w-6 text-right text-ink-3">{i + 1}</span>
                <Link href={`/opportunities/${o.id}`} className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="display text-[18px] leading-snug">{o.title}</h3>
                    <Status value={o.status} />
                    {o.needs_review && <Badge tone="caution">needs review</Badge>}
                  </div>
                  <p className="mt-0.5 line-clamp-2 max-w-3xl text-[13px] text-ink-2">{o.problem_statement}</p>
                  <p className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-3">
                    <span><span className="num text-ink">{o.scope.unique_customers}</span> customers</span>
                    <span><span className="num text-ink">{o.evidence_count}</span> evidence items</span>
                    <span className={cx(o.evidence_quality === "low" && "text-alarm")}>evidence quality {o.evidence_quality} ({pct(o.evidence_confidence)})</span>
                    {o.scope.funnel_drop_pct !== null && <span>funnel drop <span className="num text-ink">{o.scope.funnel_drop_pct.toFixed(0)}%</span></span>}
                    {o.contradictions.length > 0 && <span className="text-caution">{o.contradictions.length} contradicting</span>}
                  </p>
                </Link>
                <ScoreBar value={o.score} className="self-start pt-1" />
              </li>
            ))}
          </ul>
        )}
      </Panel>

      {modal === "compare" && <CompareModal ids={picked} onClose={() => setModal(null)} />}
      {modal === "merge" && <MergeModal ids={picked} items={rows.filter((r) => picked.includes(r.id))} onClose={() => setModal(null)} onDone={() => { setPicked([]); setModal(null); }} />}
    </>
  );
}

function CompareModal({ ids, onClose }: { ids: string[]; onClose: () => void }) {
  const q = useQuery({ queryKey: ["compare", ids], queryFn: () => get<{ items: Opportunity[]; explanation: string }>("/opportunities/compare", { ids: ids.join(",") }) });
  return (
    <Modal title="Compare opportunities" onClose={onClose} wide>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : (
        <>
          <p className="rounded-md bg-paper px-3 py-2 text-[13px]">{q.data.explanation}</p>
          <div className="overflow-x-auto">
            <table className="w-full min-w-[520px] text-[13px]">
              <thead><tr className="text-left text-xs text-ink-3"><th className="py-1 pr-3 font-medium">Factor</th>{q.data.items.map((o) => <th key={o.id} className="px-2 py-1 font-medium text-ink">{o.title}</th>)}</tr></thead>
              <tbody className="[&>tr]:border-t [&>tr]:border-rule-2">
                <tr><td className="py-2 pr-3 text-ink-2">Score</td>{q.data.items.map((o) => <td key={o.id} className="num px-2 font-semibold">{o.score.toFixed(1)}</td>)}</tr>
                <tr><td className="py-2 pr-3 text-ink-2">Customers</td>{q.data.items.map((o) => <td key={o.id} className="num px-2">{o.scope.unique_customers}</td>)}</tr>
                <tr><td className="py-2 pr-3 text-ink-2">Evidence quality</td>{q.data.items.map((o) => <td key={o.id} className="px-2"><Status value={o.evidence_quality} /></td>)}</tr>
                {q.data.items[0]?.score_breakdown.map((r, i) => (
                  <tr key={r.factor}><td className="py-2 pr-3 text-ink-2">{r.factor.replace(/_/g, " ")}</td>{q.data.items.map((o) => <td key={o.id} className="num px-2">{o.score_breakdown[i]?.score.toFixed(0) ?? "—"}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </Modal>
  );
}

function MergeModal({ ids, items, onClose, onDone }: { ids: string[]; items: Opportunity[]; onClose: () => void; onDone: () => void }) {
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail(); const router = useRouter();
  const [title, setTitle] = useState(""); const [why, setWhy] = useState("");
  const m = useMutation({
    mutationFn: () => post<Opportunity>("/opportunities/merge", { ids, title: title || undefined, rationale: why }),
    onSuccess: (o) => { toast("Merged. Evidence from every source opportunity is kept."); qc.invalidateQueries(); onDone(); router.push(`/opportunities/${o.id}`); },
    onError: fail,
  });
  return (
    <Modal title="Merge opportunities" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={why.trim().length < 3} onClick={() => m.mutate()}>Merge {ids.length} opportunities</Button></>}>
      <ul className="list-disc pl-5 text-[13px] text-ink-2">{items.map((o) => <li key={o.id}>{o.title}</li>)}</ul>
      <p className="text-[13px] text-ink-2">The highest-scoring one survives. Evidence is combined, scope and confidence are recalculated, and the result is marked for review.</p>
      <Field label="New title" hint="Optional. Leave blank to keep the survivor's title."><Input value={title} onChange={(e) => setTitle(e.target.value)} /></Field>
      <Field label="Why are these the same problem?"><Textarea value={why} onChange={(e) => setWhy(e.target.value)} /></Field>
    </Modal>
  );
}

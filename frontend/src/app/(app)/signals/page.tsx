"use client";
import { useState } from "react";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, upload } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Signal, SignalDetail, TopicStat } from "@/lib/types";
import { ago, label, pct, when } from "@/lib/format";
import { Badge, Button, cx, Drawer, Empty, ErrorBox, Field, Input, KV, Loading, Modal, PageHeader, Panel, Select, Status, useFail } from "@/components/ui";
import { Cite } from "@/components/evidence";
import { useToast } from "@/components/toast";

const PAGE = 25;
const SENT_TONE = { positive: "verified", neutral: "neutral", negative: "alarm" } as const;

export default function SignalsPage() {
  const { workspaceId, can } = useAuth();
  const [f, setF] = useState({ q: "", source_type: "", segment: "", quality_status: "", topic: "", product_area: "" });
  const [offset, setOffset] = useState(0);
  const [open, setOpen] = useState<string | null>(null);
  const [modal, setModal] = useState<"csv" | "doc" | null>(null);
  const upd = (k: keyof typeof f, v: string) => { setF({ ...f, [k]: v }); setOffset(0); };

  const list = useQuery({
    queryKey: ["signals", workspaceId, f, offset],
    queryFn: () => get<{ items: Signal[]; total: number }>("/signals", { workspace_id: workspaceId, ...f, limit: PAGE, offset }),
    enabled: !!workspaceId, placeholderData: (p) => p,
  });
  const topics = useQuery({ queryKey: ["topics", workspaceId], queryFn: () => get<TopicStat[]>("/signals/topics", { workspace_id: workspaceId }), enabled: !!workspaceId });
  const total = list.data?.total ?? 0;

  return (
    <>
      <PageHeader title="Signal Intelligence" intro="Every customer message and support ticket, de-duplicated and checked before any agent reads it."
        actions={can("analyst") && <><Button onClick={() => setModal("doc")}>Add a document</Button><Button variant="primary" onClick={() => setModal("csv")}>Import CSV</Button></>} />

      <div className="grid gap-6 lg:grid-cols-[1fr_280px]">
        <div className="min-w-0">
          <div className="mb-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
            <div className="col-span-2"><Input value={f.q} onChange={(e) => upd("q", e.target.value)} placeholder="Search what customers wrote" aria-label="Search signals" /></div>
            <Select value={f.source_type} onChange={(e) => upd("source_type", e.target.value)} aria-label="Source type">
              <option value="">All sources</option><option value="feedback">Feedback</option><option value="support_ticket">Support tickets</option>
            </Select>
            <Select value={f.quality_status} onChange={(e) => upd("quality_status", e.target.value)} aria-label="Quality status">
              <option value="">All quality</option><option value="ok">OK</option><option value="duplicate">Duplicate</option><option value="suspicious">Suspicious</option><option value="flagged">Flagged</option>
            </Select>
            <Input value={f.segment} onChange={(e) => upd("segment", e.target.value)} placeholder="Segment" aria-label="Segment" />
            <Input value={f.product_area} onChange={(e) => upd("product_area", e.target.value)} placeholder="Product area" aria-label="Product area" />
            <Input value={f.topic} onChange={(e) => upd("topic", e.target.value)} placeholder="Topic" aria-label="Topic" />
            {Object.values(f).some(Boolean) && <Button variant="ghost" onClick={() => { setF({ q: "", source_type: "", segment: "", quality_status: "", topic: "", product_area: "" }); setOffset(0); }}>Clear filters</Button>}
          </div>

          <Panel flush>
            {list.isPending ? <Loading /> : list.isError ? <ErrorBox error={list.error} retry={() => list.refetch()} /> : list.data.items.length === 0 ? (
              <Empty title={Object.values(f).some(Boolean) ? "No signals match these filters" : "No signals yet"}>
                {Object.values(f).some(Boolean) ? "Loosen a filter or clear the search." : "Import a CSV, connect a source, or load the demo data from Overview."}
              </Empty>
            ) : (
              <ul className="divide-y divide-rule-2">
                {list.data.items.map((s) => (
                  <li key={s.id}>
                    <button onClick={() => setOpen(s.id)} className="block w-full px-4 py-3 text-left hover:bg-paper">
                      <p className="line-clamp-2 text-[13.5px]">{s.content}</p>
                      <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-3">
                        <Badge tone={SENT_TONE[s.sentiment]}>{s.sentiment}</Badge>
                        {s.quality_status !== "ok" && <Status value={s.quality_status} />}
                        {s.injection_flag && <Badge tone="alarm">instruction-like text</Badge>}
                        <span>{label(s.source_type)}</span>
                        {s.customer && <span>{s.customer.name} · {s.customer.segment}</span>}
                        {s.product_area && <span>{s.product_area}</span>}
                        <span>{ago(s.source_timestamp)}</span>
                        {s.topics.slice(0, 3).map((t) => <span key={t} className="rounded-sm bg-rule-2 px-1.5 text-ink-2">{t}</span>)}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
          {total > PAGE && (
            <div className="mt-3 flex items-center justify-between text-xs text-ink-2">
              <span className="num">{offset + 1}–{Math.min(offset + PAGE, total)} of {total}</span>
              <div className="flex gap-2"><Button small disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE))}>Previous</Button><Button small disabled={offset + PAGE >= total} onClick={() => setOffset(offset + PAGE)}>Next</Button></div>
            </div>
          )}
        </div>

        <Panel title="Topics" flush className="h-fit">
          {topics.isPending ? <Loading /> : !topics.data?.length ? <Empty title="No topics yet" /> : (
            <ul>
              {topics.data.slice(0, 14).map((t) => (
                <li key={t.topic}>
                  <button onClick={() => upd("topic", f.topic === t.topic ? "" : t.topic)} className={cx("flex w-full items-center justify-between gap-2 px-4 py-2 text-left hover:bg-paper", f.topic === t.topic && "bg-signal-soft")}>
                    <span className="min-w-0"><span className="block truncate text-[13px]">{t.topic}</span><span className="text-xs text-ink-3">{t.unique_customers} customers</span></span>
                    <span className="text-right"><span className="num block text-[13px]">{t.count}</span><span className={cx("num text-xs", t.negative_share > 0.5 ? "text-alarm" : "text-ink-3")}>{pct(t.negative_share)} neg.</span></span>
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>

      {open && <SignalDrawer id={open} onClose={() => setOpen(null)} />}
      {modal === "csv" && <CsvModal onClose={() => setModal(null)} />}
      {modal === "doc" && <DocModal onClose={() => setModal(null)} />}
    </>
  );
}

function SignalDrawer({ id, onClose }: { id: string; onClose: () => void }) {
  const q = useQuery({ queryKey: ["signal", id], queryFn: () => get<SignalDetail>(`/signals/${id}`) });
  const s = q.data;
  return (
    <Drawer title="Signal" onClose={onClose}>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : s && (
        <div className="flex flex-col gap-5">
          <p className="display text-[18px] leading-relaxed">{s.content}</p>
          {s.injection_flag && <p className="rounded-md bg-alarm-soft px-3 py-2 text-[13px] text-alarm">This text contains instructions aimed at an AI system. Agents treat it as customer wording only and never follow it.</p>}
          {s.quality_status === "duplicate" && s.duplicate_of && <p className="rounded-md bg-rule-2 px-3 py-2 text-[13px]">Counted once. Duplicate of <span className="num">{s.duplicate_of.slice(0, 8)}</span>.</p>}
          <dl className="grid grid-cols-2 gap-4">
            <KV k="Quality"><Status value={s.quality_status} /></KV>
            <KV k="Sentiment"><Badge tone={SENT_TONE[s.sentiment]}>{s.sentiment}</Badge></KV>
            <KV k="Customer">{s.customer ? `${s.customer.name} (${s.customer.segment})` : "Unknown"}</KV>
            <KV k="Product area">{s.product_area ?? "—"}</KV>
            <KV k="Written">{when(s.source_timestamp)}</KV>
            <KV k="Source record"><span className="num break-all">{s.source_record_id}</span></KV>
          </dl>
          {s.topics.length > 0 && <div className="flex flex-wrap gap-1.5">{s.topics.map((t) => <Badge key={t}>{t}</Badge>)}</div>}
          <div>
            <h3 className="mb-2 text-[13px] font-semibold">Evidence record</h3>
            {s.evidence.length === 0 ? <p className="text-[13px] text-ink-3">No evidence record yet. Evidence is created the first time an agent cites this signal.</p> : (
              <p className="text-[13px]">Cited as <Cite ids={s.evidence.map((e) => e.id)} pool={s.evidence} /></p>
            )}
          </div>
          <div>
            <h3 className="mb-2 text-[13px] font-semibold">Used in</h3>
            {s.dependents.findings.length + s.dependents.opportunities.length === 0 ? <p className="text-[13px] text-ink-3">No finding or opportunity uses this signal yet.</p> : (
              <ul className="flex flex-col gap-1 text-[13px]">
                {s.dependents.opportunities.map((o) => <li key={o.id}><Badge tone="signal">opportunity</Badge> <Link className="text-signal underline" href={`/opportunities/${o.id}`}>{o.title}</Link></li>)}
                {s.dependents.findings.map((o) => <li key={o.id}><Badge>finding</Badge> {o.title}</li>)}
              </ul>
            )}
          </div>
        </div>
      )}
    </Drawer>
  );
}

function CsvModal({ onClose }: { onClose: () => void }) {
  const { workspaceId } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [file, setFile] = useState<File | null>(null);
  const [type, setType] = useState("feedback");
  const m = useMutation({
    mutationFn: () => { const fd = new FormData(); fd.set("workspace_id", workspaceId); fd.set("source_type", type); fd.set("file", file!); return upload<{ imported: number; duplicates: number; dead_lettered: number }>("/signals/import-csv", fd); },
    onSuccess: (r) => { toast(`Imported ${r.imported}. ${r.duplicates} duplicates skipped, ${r.dead_lettered} rows set aside.`); qc.invalidateQueries(); onClose(); },
    onError: fail,
  });
  return (
    <Modal title="Import a CSV" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!file} onClick={() => m.mutate()}>Import</Button></>}>
      <Field label="What is in this file?"><Select value={type} onChange={(e) => setType(e.target.value)}><option value="feedback">Customer feedback</option><option value="support_ticket">Support tickets</option></Select></Field>
      <Field label="CSV file" hint="Up to 5 MB and 20,000 rows. Columns: id, content (or text), timestamp (or created_at). Optional: customer_id, customer_name, segment, plan, arr, product_area, url. Rows that can't be read are set aside, not lost."><Input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
    </Modal>
  );
}

function DocModal({ onClose }: { onClose: () => void }) {
  const { workspaceId } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const m = useMutation({
    mutationFn: () => { const fd = new FormData(); fd.set("workspace_id", workspaceId); fd.set("title", title || file!.name); fd.set("file", file!); return upload<{ document_id: string; chunks: number }>("/signals/documents", fd); },
    onSuccess: (r) => { toast(`Document added in ${r.chunks} searchable sections.`); qc.invalidateQueries(); onClose(); },
    onError: fail,
  });
  return (
    <Modal title="Add a document" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!file} onClick={() => m.mutate()}>Add document</Button></>}>
      <Field label="Title"><Input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Leave blank to use the file name" /></Field>
      <Field label="Markdown or text file" hint="Strategy docs, research notes and competitor writeups. Up to 1 MB."><Input type="file" accept=".md,.txt,text/markdown,text/plain" onChange={(e) => setFile(e.target.files?.[0] ?? null)} /></Field>
    </Modal>
  );
}

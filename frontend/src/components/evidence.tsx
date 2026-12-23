"use client";
import { createContext, useCallback, useContext, useState, type ReactNode } from "react";
import type { Evidence } from "@/lib/types";
import { when } from "@/lib/format";
import { useQuery } from "@tanstack/react-query";
import { get } from "@/lib/api";
import { Badge, Drawer, KV, Status } from "./ui";

const Ctx = createContext<(e: Evidence | string) => void>(() => {});
export const useEvidenceDrawer = () => useContext(Ctx);

export function EvidenceProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState<Evidence | string | null>(null);
  const show = useCallback((e: Evidence | string) => setOpen(e), []);
  return (
    <Ctx.Provider value={show}>
      {children}
      {open && <EvidenceDrawer item={open} onClose={() => setOpen(null)} />}
    </Ctx.Provider>
  );
}

function EvidenceDrawer({ item, onClose }: { item: Evidence | string; onClose: () => void }) {
  const id = typeof item === "string" ? item : item.id;
  const dep = useQuery({
    queryKey: ["evidence-dependents", id],
    queryFn: () => get<{ findings: { id: string; title: string }[]; opportunities: { id: string; title: string }[]; decisions: { id: string; title: string }[]; experiments: { id: string; title: string }[] }>(`/governance/evidence/${id}/dependents`),
    retry: false,
  });
  const ev = typeof item === "string" ? null : item;
  return (
    <Drawer title={<>Evidence <span className="num text-ink-3">{id.slice(0, 8)}</span></>} onClose={onClose}>
      {!ev ? <p className="text-[13px] text-ink-3">Evidence details were not included with this reference.</p> : (
        <div className="flex flex-col gap-5">
          <blockquote className="display border-l-2 border-signal pl-4 text-[17px] leading-relaxed">“{ev.excerpt}”</blockquote>
          <dl className="grid grid-cols-2 gap-4">
            <KV k="Verification"><Status value={ev.verification_status} /></KV>
            <KV k="Source type">{ev.source_type.replace(/_/g, " ")}</KV>
            <KV k="Source record"><span className="num break-all">{ev.source_record_id}</span></KV>
            <KV k="Source timestamp">{when(ev.source_timestamp)}</KV>
            <KV k="Retrieved">{when(ev.retrieved_at)}</KV>
            <KV k="Content hash"><span className="num break-all text-xs">{ev.content_hash.slice(0, 24)}…</span></KV>
            {ev.source_uri && <KV k="Source link"><a className="break-all text-signal underline" href={ev.source_uri} target="_blank" rel="noreferrer">{ev.source_uri}</a></KV>}
          </dl>
          {ev.verification_status !== "verified" && (
            <p className="rounded-md bg-caution-soft px-3 py-2 text-[13px] text-caution">
              This evidence is {ev.verification_status.replace(/_/g, " ")}. Claims that rest on it are shown with reduced confidence.
            </p>
          )}
          <div>
            <h3 className="mb-2 text-[13px] font-semibold">What depends on it</h3>
            {dep.isPending ? <p className="text-[13px] text-ink-3">Checking…</p> : dep.isError ? <p className="text-[13px] text-ink-3">Dependents aren't available for your role.</p> : (
              <ul className="flex flex-col gap-1 text-[13px]">
                {(["findings", "opportunities", "decisions", "experiments"] as const).flatMap((k) => (dep.data[k] ?? []).map((d) => (
                  <li key={k + d.id} className="flex items-center gap-2"><Badge>{k.slice(0, -1)}</Badge>{d.title}</li>
                )))}
                {Object.values(dep.data).every((v) => !v.length) && <li className="text-ink-3">Nothing cites this yet.</li>}
              </ul>
            )}
          </div>
        </div>
      )}
    </Drawer>
  );
}

/** Footnote-style citation chips. `pool` resolves ids to evidence rows so the drawer can show the excerpt. */
export function Cite({ ids, pool, limit = 5 }: { ids: string[]; pool: Evidence[]; limit?: number }) {
  const show = useEvidenceDrawer();
  const [all, setAll] = useState(false);
  if (!ids.length) return <Badge tone="caution" className="align-middle">uncited</Badge>;
  const byId = new Map(pool.map((e, i) => [e.id, { e, n: i + 1 }]));
  return (
    <span className="ml-1 inline-flex flex-wrap gap-0.5 align-baseline">
      {(all ? ids : ids.slice(0, limit)).map((id) => {
        const hit = byId.get(id);
        const ok = hit?.e.verification_status === "verified";
        return (
          <button key={id} onClick={() => show(hit?.e ?? id)} title={hit ? hit.e.excerpt : "Open evidence"}
            className={`num rounded-sm px-1 text-[10.5px] leading-4 ${ok ? "bg-signal-soft text-signal hover:bg-signal hover:text-white" : "bg-caution-soft text-caution hover:bg-caution hover:text-white"}`}>
            {hit ? `e${hit.n}` : id.slice(0, 4)}
          </button>
        );
      })}
      {!all && ids.length > limit && (
        <button onClick={() => setAll(true)} className="num rounded-sm bg-rule-2 px-1 text-[10.5px] leading-4 text-ink-2 hover:bg-rule" aria-label={`Show ${ids.length - limit} more citations`}>+{ids.length - limit}</button>
      )}
    </span>
  );
}

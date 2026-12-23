"use client";
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, patch, post, put } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ROLES, type AuditLog, type Member, type Role, type ToolPermission, type Weights, type WorkspaceSettings } from "@/lib/types";
import { ago, label, sentence, when } from "@/lib/format";
import { Badge, Button, Confirm, Empty, ErrorBox, Field, Input, Json, Loading, Modal, PageHeader, Panel, Select, Status, Table, Tabs, td, Textarea, useFail } from "@/components/ui";
import { useToast } from "@/components/toast";

type Tab = "scoring" | "strategy" | "members" | "tools" | "audit" | "data";

export default function SettingsPage() {
  const { can } = useAuth();
  const [tab, setTab] = useState<Tab>("scoring");
  const tabs: { id: Tab; label: string }[] = [
    { id: "scoring", label: "Scoring" }, { id: "strategy", label: "Strategy & funnels" },
    ...(can("admin") ? [{ id: "members" as Tab, label: "Members" }] : []),
    { id: "tools", label: "Agent permissions" },
    ...(can("admin") ? [{ id: "audit" as Tab, label: "Audit log" }, { id: "data" as Tab, label: "Data & retention" }] : []),
  ];
  return (
    <>
      <PageHeader title="Settings & Governance" intro="How opportunities are scored, who can do what, what agents are allowed to touch, and a record of everything that happened." />
      <Tabs tabs={tabs} value={tab} onChange={setTab} />
      {tab === "scoring" && <Scoring />}{tab === "strategy" && <Strategy />}{tab === "members" && <Members />}
      {tab === "tools" && <Tools />}{tab === "audit" && <Audit />}{tab === "data" && <DataTab />}
    </>
  );
}

function useSettings() {
  const { workspaceId } = useAuth();
  return useQuery({ queryKey: ["settings", workspaceId], queryFn: () => get<WorkspaceSettings>(`/workspaces/${workspaceId}/settings`), enabled: !!workspaceId });
}
function useSaveSettings(done: string) {
  const { workspaceId } = useAuth(); const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  return useMutation({
    mutationFn: (s: WorkspaceSettings) => put<WorkspaceSettings>(`/workspaces/${workspaceId}/settings`, s),
    onSuccess: (r) => { qc.setQueryData(["settings", workspaceId], r); qc.invalidateQueries({ queryKey: ["opportunities"] }); toast(done); },
    onError: fail,
  });
}

const WEIGHT_KEYS: (keyof Weights)[] = ["customer_impact", "business_impact", "strategic_alignment", "evidence_confidence", "reach", "implementation_feasibility"];

function Scoring() {
  const { can } = useAuth();
  const q = useSettings(); const save = useSaveSettings("Scoring saved. Every opportunity was re-ranked.");
  const [s, setS] = useState<WorkspaceSettings | null>(null);
  useEffect(() => { if (q.data) setS(q.data); }, [q.data]);
  if (q.isPending || !s) return q.isError ? <ErrorBox error={q.error} /> : <Loading />;
  const sum = WEIGHT_KEYS.reduce((a, k) => a + s.scoring.weights[k], 0);
  const ok = Math.abs(sum - 1) < 0.005;
  const set = (k: keyof Weights, v: number) => setS({ ...s, scoring: { ...s.scoring, weights: { ...s.scoring.weights, [k]: v } } });
  return (
    <Panel title="How opportunities are scored" className="max-w-2xl">
      <fieldset disabled={!can("admin")} className="flex flex-col gap-4">
        <Field label="Method"><Select value={s.scoring.method} onChange={(e) => setS({ ...s, scoring: { ...s.scoring, method: e.target.value as "weighted" | "rice" } })}><option value="weighted">Weighted factors</option><option value="rice">RICE (reach, impact, confidence, effort)</option></Select></Field>
        {s.scoring.method === "weighted" && (
          <>
            {WEIGHT_KEYS.map((k) => (
              <Field key={k} label={sentence(k)}>
                <div className="flex items-center gap-3"><input type="range" min={0} max={1} step={0.05} value={s.scoring.weights[k]} onChange={(e) => set(k, Number(e.target.value))} className="flex-1 accent-[var(--color-signal)]" /><span className="num w-10 text-right">{s.scoring.weights[k].toFixed(2)}</span></div>
              </Field>
            ))}
            <p className={`num text-[13px] ${ok ? "text-verified" : "text-alarm"}`}>Weights total {sum.toFixed(2)}. They must total 1.00.</p>
          </>
        )}
        {can("admin") ? <div><Button variant="primary" busy={save.isPending} disabled={s.scoring.method === "weighted" && !ok} onClick={() => save.mutate(s)}>Save scoring</Button></div> : <p className="text-xs text-ink-3">Only admins can change scoring.</p>}
      </fieldset>
    </Panel>
  );
}

function Strategy() {
  const { can } = useAuth();
  const q = useSettings(); const save = useSaveSettings("Strategy settings saved.");
  const [s, setS] = useState<WorkspaceSettings | null>(null);
  const [prio, setPrio] = useState(""); const [funnels, setFunnels] = useState(""); const [map, setMap] = useState("");
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!q.data) return;
    setS(q.data); setPrio(q.data.strategic_priorities.join("\n"));
    setFunnels(Object.entries(q.data.funnels).map(([k, v]) => `${k}: ${v.join(" > ")}`).join("\n"));
    setMap(Object.entries(q.data.topic_step_map).map(([k, v]) => `${k}: ${v}`).join("\n"));
  }, [q.data]);
  if (q.isPending || !s) return q.isError ? <ErrorBox error={q.error} /> : <Loading />;

  function submit() {
    try {
      const parseLines = (t: string) => t.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => { const i = l.indexOf(":"); if (i < 1) throw new Error(`"${l}" needs a name, a colon, then a value`); return [l.slice(0, i).trim(), l.slice(i + 1).trim()] as const; });
      const f = Object.fromEntries(parseLines(funnels).map(([k, v]) => [k, v.split(">").map((x) => x.trim()).filter(Boolean)]));
      const m = Object.fromEntries(parseLines(map));
      setErr(null);
      save.mutate({ ...s!, strategic_priorities: prio.split("\n").map((x) => x.trim()).filter(Boolean), funnels: f, topic_step_map: m });
    } catch (e) { setErr((e as Error).message); }
  }
  return (
    <Panel title="What matters to this workspace" className="max-w-2xl">
      <fieldset disabled={!can("admin")} className="flex flex-col gap-4">
        <Field label="Strategic priorities" hint="One per line. Opportunities that match a priority score higher on strategic alignment."><Textarea value={prio} onChange={(e) => setPrio(e.target.value)} /></Field>
        <Field label="Funnels" hint="One per line: name, a colon, then ordered event names separated by >. Example: onboarding: signup > workspace_created > first_dashboard"><Textarea value={funnels} onChange={(e) => setFunnels(e.target.value)} className="num" /></Field>
        <Field label="Topic to funnel step" hint="One per line: topic, a colon, then the event it affects. Lets agents link complaints to measured drop-off."><Textarea value={map} onChange={(e) => setMap(e.target.value)} className="num" /></Field>
        <Field label="Keep raw data for (days)"><Input type="number" min={1} value={s.retention_days} onChange={(e) => setS({ ...s, retention_days: Number(e.target.value) })} /></Field>
        {err && <p role="alert" className="text-[13px] text-alarm">{err}</p>}
        {can("admin") ? <div><Button variant="primary" busy={save.isPending} onClick={submit}>Save</Button></div> : <p className="text-xs text-ink-3">Only admins can change these settings.</p>}
      </fieldset>
    </Panel>
  );
}

function Members() {
  const { role, me, can } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [add, setAdd] = useState(false);
  const q = useQuery({ queryKey: ["members"], queryFn: () => get<Member[]>("/governance/members") });
  const change = useMutation({
    mutationFn: (v: { id: string; role: Role }) => patch<Member>(`/governance/members/${v.id}`, { role: v.role }),
    onSuccess: () => { toast("Role updated."); qc.invalidateQueries({ queryKey: ["members"] }); }, onError: fail,
  });
  return (
    <Panel title="People in this organization" flush action={<Button small variant="primary" onClick={() => setAdd(true)}>Add member</Button>}>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : (
        <Table head={["Name", "Email", "Role"]}>
          {q.data.map((m) => (
            <tr key={m.user_id}>
              <td className={td}>{m.name}{m.user_id === me?.user.id && <Badge className="ml-2">you</Badge>}</td><td className={td}>{m.email}</td>
              <td className={td}>{role === "owner" ? <Select className="w-32" value={m.role} onChange={(e) => change.mutate({ id: m.user_id, role: e.target.value as Role })} aria-label={`Role for ${m.name}`}>{ROLES.map((r) => <option key={r} value={r}>{r}</option>)}</Select> : <Badge>{m.role}</Badge>}</td>
            </tr>
          ))}
        </Table>
      )}
      <div className="border-t border-rule-2 px-4 py-3 text-xs text-ink-3">
        Viewers read. Analysts start investigations and import data. PMs decide on opportunities and approve plans. Admins approve external writes, manage integrations and settings. Owners change roles. {!can("owner") && "Only owners can change roles."}
      </div>
      {add && <AddMember onClose={() => setAdd(false)} />}
    </Panel>
  );
}
function AddMember({ onClose }: { onClose: () => void }) {
  const { role } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [v, setV] = useState({ email: "", name: "", role: "analyst" as Role, password: "" });
  const m = useMutation({ mutationFn: () => post("/governance/members", v), onSuccess: () => { toast("Member added. Share the password with them securely."); qc.invalidateQueries({ queryKey: ["members"] }); onClose(); }, onError: fail });
  return (
    <Modal title="Add a member" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} disabled={!v.email || !v.name || v.password.length < 8} onClick={() => m.mutate()}>Add member</Button></>}>
      <Field label="Name"><Input value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} /></Field>
      <Field label="Email"><Input type="email" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} /></Field>
      <Field label="Role" hint="You can't grant a role above your own."><Select value={v.role} onChange={(e) => setV({ ...v, role: e.target.value as Role })}>{ROLES.filter((r) => ROLES.indexOf(r) <= ROLES.indexOf(role)).map((r) => <option key={r} value={r}>{r}</option>)}</Select></Field>
      <Field label="Temporary password" hint="At least 8 characters."><Input type="password" autoComplete="new-password" value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} /></Field>
    </Modal>
  );
}

function Tools() {
  const q = useQuery({ queryKey: ["tool-permissions"], queryFn: () => get<ToolPermission[]>("/governance/tool-permissions") });
  return (
    <Panel title="What agents can call" flush>
      <p className="border-b border-rule-2 px-4 py-3 text-[13px] text-ink-2">Agents only get read, analyze and draft access. Tools that write to another system need a person's approval, and the permission is granted for that one action only. This table is defined in code, not by a model.</p>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : (
        <Table head={["Tool", "Permission", "Needs approval", "Agents allowed"]}>
          {q.data.map((t) => (
            <tr key={t.server + t.tool}>
              <td className={td}><span className="num">{t.server}.{t.tool}</span><p className="text-xs text-ink-3">{t.description}</p></td>
              <td className={td}><Badge tone={t.permission === "read" || t.permission === "analyze" ? "neutral" : "caution"}>{t.permission.replace("_", " ")}</Badge></td>
              <td className={td}>{t.approval_required ? <Badge tone="caution">yes</Badge> : "no"}</td>
              <td className={`${td} text-xs`}>{t.agents_allowed.length ? t.agents_allowed.map(label).join(", ") : <span className="text-ink-3">none (approval executor only)</span>}</td>
            </tr>
          ))}
        </Table>
      )}
    </Panel>
  );
}

function Audit() {
  const { workspaceId } = useAuth();
  const [off, setOff] = useState(0); const [action, setAction] = useState("");
  const [open, setOpen] = useState<AuditLog | null>(null);
  const q = useQuery({ queryKey: ["audit", workspaceId, off, action], queryFn: () => get<{ items: AuditLog[]; total: number }>("/governance/audit-logs", { workspace_id: workspaceId, limit: 50, offset: off, action }), enabled: !!workspaceId, placeholderData: (p) => p });
  return (
    <>
      <div className="mb-3 flex items-center gap-3"><Input className="max-w-xs" value={action} onChange={(e) => { setAction(e.target.value); setOff(0); }} placeholder="Filter by action, e.g. approval.executed" aria-label="Filter by action" /><span className="text-xs text-ink-3">The log is append-only. Entries can't be edited or deleted.</span></div>
      <Panel flush>
        {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : q.data.items.length === 0 ? <Empty title="No matching entries" /> : (
          <Table head={["When", "Who", "Action", "Target"]}>
            {q.data.items.map((l) => (
              <tr key={l.id} className="cursor-pointer hover:bg-paper" onClick={() => setOpen(l)}>
                <td className={td}>{when(l.created_at)}</td>
                <td className={td}><Badge tone={l.actor_type === "agent" ? "signal" : "neutral"}>{l.actor_type}</Badge> {l.actor_name ?? ""}</td>
                <td className={`${td} num`}>{l.action}</td>
                <td className={td}>{label(l.target_type)} <span className="num text-ink-3">{l.target_id.slice(0, 8)}</span></td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
      {q.data && q.data.total > 50 && (
        <div className="mt-3 flex items-center justify-between text-xs text-ink-2"><span className="num">{off + 1}–{Math.min(off + 50, q.data.total)} of {q.data.total}</span>
          <div className="flex gap-2"><Button small disabled={off === 0} onClick={() => setOff(Math.max(0, off - 50))}>Newer</Button><Button small disabled={off + 50 >= q.data.total} onClick={() => setOff(off + 50)}>Older</Button></div></div>
      )}
      {open && <Modal title={open.action} onClose={() => setOpen(null)} wide><p className="text-xs text-ink-3">{when(open.created_at)} · {open.actor_type} {open.actor_name ?? open.actor_id}</p><Json value={open.details} /></Modal>}
    </>
  );
}

function DataTab() {
  const { workspaceId } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const settings = useSettings();
  const [confirm, setConfirm] = useState<"purge" | "demo" | null>(null);
  const purge = useMutation({
    mutationFn: () => post<{ purged: Record<string, number> }>("/governance/retention/purge", {}, { workspace_id: workspaceId }),
    onSuccess: (r) => { toast(`Purged: ${Object.entries(r.purged).map(([k, v]) => `${v} ${label(k)}`).join(", ") || "nothing past retention"}.`); setConfirm(null); qc.invalidateQueries(); }, onError: fail,
  });
  const demo = useMutation({
    mutationFn: () => post<{ counts: Record<string, number> }>(`/workspaces/${workspaceId}/demo-data`),
    onSuccess: (r) => { toast(`Loaded ${r.counts.customers} fictional customers and ${r.counts.feedback} feedback records.`); setConfirm(null); qc.invalidateQueries(); }, onError: fail,
  });
  return (
    <div className="flex max-w-2xl flex-col gap-6">
      <Panel title="Retention">
        <p className="mb-3 text-[13px] text-ink-2">Raw records older than {settings.data?.retention_days ?? "…"} days are removed on a schedule. You can also run it now. Evidence that findings already cite keeps its excerpt and hash, and is marked as source deleted.</p>
        <Button variant="danger" onClick={() => setConfirm("purge")}>Purge expired data now</Button>
      </Panel>
      <Panel title="Demo data">
        <p className="mb-3 text-[13px] text-ink-2">Adds a fictional company's customers, feedback, tickets, product events and issues to this workspace. Safe to run more than once.</p>
        <Button onClick={() => setConfirm("demo")}>Load fictional demo data</Button>
      </Panel>
      {confirm === "purge" && <Confirm danger title="Purge expired data?" confirm="Purge" busy={purge.isPending} onClose={() => setConfirm(null)} onConfirm={() => purge.mutate()}>This permanently deletes raw records older than the retention period in this workspace. It is recorded in the audit log.</Confirm>}
      {confirm === "demo" && <Confirm title="Load demo data?" confirm="Load demo data" busy={demo.isPending} onClose={() => setConfirm(null)} onConfirm={() => demo.mutate()}>Fictional records will be mixed in with this workspace's real data. Use a separate workspace if that matters.</Confirm>}
    </div>
  );
}

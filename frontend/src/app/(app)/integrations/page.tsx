"use client";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { del, get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Integration, SyncJob } from "@/lib/types";
import { ago, label, when } from "@/lib/format";
import { Badge, Button, Confirm, Empty, ErrorBox, Field, Input, Loading, Modal, PageHeader, Panel, Select, Status, Table, td, useFail } from "@/components/ui";
import { useToast } from "@/components/toast";

const KINDS: Record<string, string[]> = {
  seed: ["feedback", "support_tickets", "analytics", "engineering", "market"], csv: ["feedback", "support_tickets"],
  webhook: ["feedback", "support_tickets", "analytics", "engineering"], intercom: ["feedback", "support_tickets"],
  posthog: ["analytics"], linear: ["engineering"], jira: ["engineering"], internal: ["engineering"],
};
const PROVIDER_NOTE: Record<string, string> = {
  seed: "Bundled fictional data for trying ProductOS.", csv: "Created automatically when you import a CSV.", webhook: "Your system pushes records to a private URL we give you.",
  intercom: "Pulls conversations and tickets.", posthog: "Pulls product events.", linear: "Pulls issues.", jira: "Pulls issues.", internal: "Reads the built-in engineering data.",
};
type FieldSpec = { key: string; label: string; secret?: boolean; placeholder?: string; target: "config" | "credentials" };
const FIELDS: Record<string, FieldSpec[]> = {
  intercom: [{ key: "access_token", label: "Access token", secret: true, target: "credentials" }],
  posthog: [{ key: "host", label: "Host", placeholder: "https://app.posthog.com", target: "config" }, { key: "project_id", label: "Project ID", target: "config" }, { key: "personal_api_key", label: "Personal API key", secret: true, target: "credentials" }],
  linear: [{ key: "api_key", label: "API key", secret: true, target: "credentials" }],
  jira: [{ key: "base_url", label: "Site URL", placeholder: "https://your-team.atlassian.net", target: "config" }, { key: "jql", label: "JQL filter", placeholder: "project = PROD order by updated asc", target: "config" }, { key: "email", label: "Account email", target: "credentials" }, { key: "api_token", label: "API token", secret: true, target: "credentials" }],
};
const PULL = new Set(["seed", "intercom", "posthog", "linear", "jira", "internal"]);

export default function IntegrationsPage() {
  const { workspaceId, can } = useAuth();
  const [add, setAdd] = useState(false);
  const [jobsFor, setJobsFor] = useState<Integration | null>(null);
  const [rm, setRm] = useState<Integration | null>(null);
  const [secret, setSecret] = useState<{ id: string; value: string } | null>(null);
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const q = useQuery({ queryKey: ["integrations", workspaceId], queryFn: () => get<Integration[]>("/integrations", { workspace_id: workspaceId }), enabled: !!workspaceId });
  const sync = useMutation({
    mutationFn: (i: Integration) => post<SyncJob>(`/integrations/${i.id}/sync`),
    onSuccess: (_, i) => { toast("Sync queued."); qc.invalidateQueries({ queryKey: ["sync-jobs", i.id] }); setJobsFor(i); },
    onError: fail,
  });
  const remove = useMutation({
    mutationFn: (i: Integration) => del(`/integrations/${i.id}`),
    onSuccess: () => { toast("Integration removed. Signals already collected stay in place."); setRm(null); qc.invalidateQueries({ queryKey: ["integrations"] }); },
    onError: fail,
  });

  return (
    <>
      <PageHeader title="Integrations" intro="Where signals come from and what agents can reach. Credentials are stored encrypted and are never shown again."
        actions={can("admin") && <Button variant="primary" onClick={() => setAdd(true)}>Add integration</Button>} />
      {secret && (
        <Panel className="mb-6 border-caution/50 bg-caution-soft/50" title="Copy your webhook secret now">
          <p className="mb-2 text-[13px]">This is the only time it is shown. Sign each request body with HMAC-SHA256 and send it as <span className="num">X-Signature: sha256=&lt;hex&gt;</span> with a unique <span className="num">X-Delivery-Id</span>.</p>
          <p className="num break-all rounded bg-surface px-3 py-2 text-xs select-all">{secret.value}</p>
          <p className="num mt-2 break-all text-xs text-ink-2">POST {(process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1")}/integrations/{secret.id}/webhook</p>
          <Button small className="mt-3" onClick={() => setSecret(null)}>I've saved it</Button>
        </Panel>
      )}
      <Panel flush>
        {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : q.data.length === 0 ? <Empty title="No integrations">Add a source, or load the demo data from Overview.</Empty> : (
          <Table head={["Source", "Feeds", "Status", "Last synced", ""]}>
            {q.data.map((i) => (
              <tr key={i.id}>
                <td className={td}><span className="font-medium">{label(i.provider)}</span><p className="text-xs text-ink-3">{PROVIDER_NOTE[i.provider]}</p></td>
                <td className={td}>{label(i.kind)}</td>
                <td className={td}><Status value={i.status} /></td>
                <td className={td}>{ago(i.last_synced_at)}</td>
                <td className={`${td} text-right`}>
                  <div className="flex justify-end gap-1.5">
                    <Button small onClick={() => setJobsFor(i)}>History</Button>
                    {can("pm") && PULL.has(i.provider) && <Button small busy={sync.isPending && sync.variables?.id === i.id} onClick={() => sync.mutate(i)}>Sync now</Button>}
                    {can("admin") && <Button small variant="danger" onClick={() => setRm(i)}>Remove</Button>}
                  </div>
                </td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
      {add && <AddModal onClose={() => setAdd(false)} onCreated={(i) => { setAdd(false); if (i.webhook_secret) setSecret({ id: i.id, value: i.webhook_secret }); qc.invalidateQueries({ queryKey: ["integrations"] }); }} />}
      {jobsFor && <JobsModal i={jobsFor} onClose={() => setJobsFor(null)} />}
      {rm && <Confirm danger title={`Remove ${label(rm.provider)}?`} confirm="Remove integration" busy={remove.isPending} onClose={() => setRm(null)} onConfirm={() => remove.mutate(rm)}>Its stored credentials are deleted and it stops syncing. Signals already collected are kept.</Confirm>}
    </>
  );
}

function AddModal({ onClose, onCreated }: { onClose: () => void; onCreated: (i: Integration) => void }) {
  const { workspaceId } = useAuth();
  const fail = useFail();
  const [provider, setProvider] = useState("webhook");
  const [kind, setKind] = useState("feedback");
  const [vals, setVals] = useState<Record<string, string>>({});
  const fields = FIELDS[provider] ?? [];
  const m = useMutation({
    mutationFn: () => {
      const config: Record<string, string> = {}, credentials: Record<string, string> = {};
      for (const f of fields) if (vals[f.key]) (f.target === "config" ? config : credentials)[f.key] = vals[f.key];
      return post<Integration>("/integrations", { workspace_id: workspaceId, provider, kind, config, credentials: Object.keys(credentials).length ? credentials : undefined });
    },
    onSuccess: onCreated, onError: fail,
  });
  return (
    <Modal title="Add an integration" onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant="primary" busy={m.isPending} onClick={() => m.mutate()}>Add integration</Button></>}>
      <Field label="Provider"><Select value={provider} onChange={(e) => { setProvider(e.target.value); setKind(KINDS[e.target.value][0]); setVals({}); }}>{Object.keys(KINDS).map((p) => <option key={p} value={p}>{label(p)}</option>)}</Select></Field>
      <Field label="What it provides" hint={PROVIDER_NOTE[provider]}><Select value={kind} onChange={(e) => setKind(e.target.value)}>{KINDS[provider].map((k) => <option key={k} value={k}>{label(k)}</option>)}</Select></Field>
      {fields.map((f) => <Field key={f.key} label={f.label}><Input type={f.secret ? "password" : "text"} autoComplete="off" placeholder={f.placeholder} value={vals[f.key] ?? ""} onChange={(e) => setVals({ ...vals, [f.key]: e.target.value })} /></Field>)}
      {["intercom", "posthog", "linear", "jira"].includes(provider) && <p className="rounded-md bg-caution-soft px-3 py-2 text-[13px] text-caution">This connector has not been tested against the live service yet. Run a sync and check the result before relying on it.</p>}
    </Modal>
  );
}

function JobsModal({ i, onClose }: { i: Integration; onClose: () => void }) {
  const q = useQuery({
    queryKey: ["sync-jobs", i.id], queryFn: () => get<SyncJob[]>(`/integrations/${i.id}/sync-jobs`),
    refetchInterval: (query) => (query.state.data?.some((j) => j.status === "queued" || j.status === "running") ? 2500 : false),
  });
  return (
    <Modal title={`${label(i.provider)} sync history`} wide onClose={onClose}>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : q.data.length === 0 ? <p className="text-[13px] text-ink-3">No syncs yet.</p> : (
        <Table head={["Started", "Status", "Fetched", "Ingested", "Duplicates", "Set aside"]}>
          {q.data.map((j) => (
            <tr key={j.id}>
              <td className={td}>{when(j.started_at)}</td>
              <td className={td}><Status value={j.status} />{j.error && <p className="mt-1 max-w-48 text-xs text-alarm">{j.error}</p>}</td>
              <td className={`${td} num`}>{j.stats.fetched ?? 0}</td><td className={`${td} num`}>{j.stats.ingested ?? 0}</td>
              <td className={`${td} num`}>{j.stats.duplicates ?? 0}</td><td className={`${td} num`}>{j.stats.dead_lettered ?? 0}</td>
            </tr>
          ))}
        </Table>
      )}
      {i.provider === "webhook" && <Badge>Push source: it receives records, it doesn't sync.</Badge>}
    </Modal>
  );
}

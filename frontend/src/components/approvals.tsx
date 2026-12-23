"use client";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { ROLES, type Approval } from "@/lib/types";
import { ago, sentence, when } from "@/lib/format";
import { Badge, Button, Empty, ErrorBox, Field, Json, Loading, Modal, Panel, Select, Status, Textarea, useFail } from "./ui";
import { useToast } from "./toast";

export function ApprovalCard({ a }: { a: Approval }) {
  const { role } = useAuth();
  const [open, setOpen] = useState(false);
  const allowed = ROLES.indexOf(role) >= ROLES.indexOf(a.required_role);
  return (
    <Panel>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="text-[14px] font-semibold">{sentence(a.action_type)}</h3><Status value={a.status} /><Badge>{a.permission.replace("_", " ")}</Badge>
          </div>
          <p className="mt-1 text-xs text-ink-3">Requested {ago(a.created_at)} · needs {a.required_role} or above · expires {when(a.expires_at)}</p>
          {a.decided_by_name && <p className="mt-1 text-xs text-ink-2">{a.status === "rejected" ? "Rejected" : "Approved"} by {a.decided_by_name}, {ago(a.decided_at)}{a.decision_note ? `: “${a.decision_note}”` : ""}</p>}
          {a.status === "failed" && <p className="mt-1 text-[13px] text-alarm">The external action failed. Nothing was written twice. {String((a.execution_result as { error?: string } | null)?.error ?? "")}</p>}
        </div>
        <Button variant={a.status === "pending" ? "primary" : "secondary"} onClick={() => setOpen(true)}>{a.status === "pending" ? "Review" : "View details"}</Button>
      </div>
      {open && <DecideModal a={a} allowed={allowed} onClose={() => setOpen(false)} />}
    </Panel>
  );
}

function DecideModal({ a, allowed, onClose }: { a: Approval; allowed: boolean; onClose: () => void }) {
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [note, setNote] = useState("");
  const m = useMutation({
    mutationFn: (decision: "approve" | "reject") => post<Approval>(`/approvals/${a.id}/decide`, { decision, note: note || undefined }),
    onSuccess: (r) => { toast(r.status === "executed" ? "Approved and sent. The external issue was created." : r.status === "rejected" ? "Rejected. Nothing was sent." : `Approval is now ${r.status}.`); qc.invalidateQueries(); onClose(); },
    onError: fail,
  });
  const pending = a.status === "pending";
  return (
    <Modal title={sentence(a.action_type)} wide onClose={onClose}
      footer={pending && allowed ? <><Button variant="danger" busy={m.isPending} onClick={() => m.mutate("reject")}>Reject</Button><Button variant="primary" busy={m.isPending} onClick={() => m.mutate("approve")}>Approve and send</Button></> : <Button onClick={onClose}>Close</Button>}>
      <p className="text-[13px] text-ink-2">This is exactly what will be sent to the external system if you approve. It can't change after approval.</p>
      <Json value={a.payload} />
      <p className="num break-all text-xs text-ink-3">payload hash {a.payload_hash}</p>
      {a.execution_result && <><h3 className="text-[13px] font-semibold">Result</h3><Json value={a.execution_result} /></>}
      {pending && !allowed && <p className="rounded-md bg-caution-soft px-3 py-2 text-[13px] text-caution">This action needs the {a.required_role} role. Ask someone with that role to approve it.</p>}
      {pending && allowed && <Field label="Note" hint="Optional. Saved with the decision."><Textarea value={note} onChange={(e) => setNote(e.target.value)} /></Field>}
    </Modal>
  );
}

export function ApprovalsList() {
  const { workspaceId } = useAuth();
  const [status, setStatus] = useState("pending");
  const q = useQuery({ queryKey: ["approvals", workspaceId, status], queryFn: () => get<Approval[]>("/approvals", { workspace_id: workspaceId, status }), enabled: !!workspaceId });
  return (
    <>
      <div className="mb-3 flex items-center justify-between gap-3">
        <p className="max-w-xl text-[13px] text-ink-2">Agents can only draft. Anything that writes to another system waits here until a person with the right role approves it.</p>
        <Select className="w-36" value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Approval status">
          {["pending", "executed", "rejected", "failed", "expired"].map((s) => <option key={s} value={s}>{s}</option>)}
        </Select>
      </div>
      {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : q.data.length === 0 ? <Panel><Empty title={status === "pending" ? "Nothing is waiting for approval" : `No ${status} approvals`}>{status === "pending" ? "Approve an experiment plan to create its tracking issue request." : ""}</Empty></Panel> : (
        <div className="flex flex-col gap-3">{q.data.map((a) => <ApprovalCard key={a.id} a={a} />)}</div>
      )}
    </>
  );
}

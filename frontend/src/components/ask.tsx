"use client";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { InvestigationSummary } from "@/lib/types";
import { Button, Textarea, useFail } from "./ui";

const EXAMPLES = [
  "Why are new users abandoning onboarding?",
  "70% of customers asked for a mobile app. Is that true?",
  "Which dashboard problems affect our enterprise customers most?",
];

export function AskBox() {
  const { workspaceId, can } = useAuth();
  const router = useRouter();
  const qc = useQueryClient();
  const fail = useFail();
  const [q, setQ] = useState("");
  const m = useMutation({
    mutationFn: () => post<InvestigationSummary>("/investigations", { workspace_id: workspaceId, question: q.trim() }),
    onSuccess: (r) => { qc.invalidateQueries({ queryKey: ["investigations"] }); router.push(`/agents/${r.id}`); },
    onError: fail,
  });
  if (!can("analyst")) return <p className="text-[13px] text-ink-3">Your role can read results but not start investigations.</p>;
  return (
    <form onSubmit={(e) => { e.preventDefault(); if (q.trim().length >= 5) m.mutate(); }} className="flex flex-col gap-3">
      <Textarea value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask a product question, or paste a claim to check." aria-label="Investigation question" maxLength={1000} />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5">
          {EXAMPLES.map((x) => <button type="button" key={x} onClick={() => setQ(x)} className="rounded-full border border-rule px-2.5 py-1 text-xs text-ink-2 hover:bg-paper">{x}</button>)}
        </div>
        <Button type="submit" variant="primary" busy={m.isPending} disabled={q.trim().length < 5}>Start investigation</Button>
      </div>
    </form>
  );
}

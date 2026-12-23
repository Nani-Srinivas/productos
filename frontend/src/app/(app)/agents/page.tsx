"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { get } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { InvestigationSummary } from "@/lib/types";
import { ago, dur } from "@/lib/format";
import { Empty, ErrorBox, Loading, PageHeader, Panel, Status, Table, td } from "@/components/ui";
import { AskBox } from "@/components/ask";

export default function AgentsPage() {
  const { workspaceId } = useAuth();
  const q = useQuery({
    queryKey: ["investigations", workspaceId], queryFn: () => get<InvestigationSummary[]>("/investigations", { workspace_id: workspaceId, limit: 50 }), enabled: !!workspaceId,
    refetchInterval: (query) => (query.state.data?.some((i) => i.status === "queued" || i.status === "running") ? 3000 : false),
  });
  return (
    <>
      <PageHeader title="Agent Activity" intro="Every investigation, what each agent did, which tools it called, and what it could not verify." />
      <Panel title="New investigation" className="mb-6"><AskBox /></Panel>
      <Panel flush>
        {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} retry={() => q.refetch()} /> : q.data.length === 0 ? <Empty title="No investigations yet">Ask a question above. Results show up here as soon as the agents start.</Empty> : (
          <Table head={["Question", "Status", "Opportunities", "Duration", "Started"]}>
            {q.data.map((i) => (
              <tr key={i.id} className="hover:bg-paper">
                <td className={`${td} max-w-md`}><Link href={`/agents/${i.id}`} className="font-medium hover:text-signal">{i.question}</Link></td>
                <td className={td}><Status value={i.status} /></td>
                <td className={`${td} num`}>{i.opportunity_count}</td>
                <td className={`${td} num`}>{dur(i.duration_ms)}</td>
                <td className={td}>{ago(i.created_at)}</td>
              </tr>
            ))}
          </Table>
        )}
      </Panel>
    </>
  );
}

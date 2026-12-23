"use client";
import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useQuery } from "@tanstack/react-query";
import { get } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { Experiment } from "@/lib/types";
import { ago } from "@/lib/format";
import { Empty, ErrorBox, Loading, PageHeader, Panel, Status, Table, Tabs, td } from "@/components/ui";
import { ApprovalsList } from "@/components/approvals";

export default function Page() { return <Suspense fallback={<Loading />}><Experiments /></Suspense>; }

function Experiments() {
  const { workspaceId } = useAuth();
  const sp = useSearchParams(); const router = useRouter();
  const [tab, setTab] = useState<"experiments" | "approvals">(sp.get("tab") === "approvals" ? "approvals" : "experiments");
  const q = useQuery({
    queryKey: ["experiments", workspaceId], queryFn: () => get<Experiment[]>("/experiments", { workspace_id: workspaceId }), enabled: !!workspaceId,
    refetchInterval: (query) => (query.state.data?.some((e) => e.status === "drafting") ? 3000 : false),
  });
  return (
    <>
      <PageHeader title="Experiments" intro="Plans drafted from accepted opportunities. You review every plan, and every external write, before anything happens." />
      <Tabs value={tab} onChange={(t) => { setTab(t); router.replace(t === "approvals" ? "/experiments?tab=approvals" : "/experiments"); }} tabs={[{ id: "experiments", label: "Experiments", count: q.data?.length }, { id: "approvals", label: "Approvals" }]} />
      {tab === "approvals" ? <ApprovalsList /> : (
        <Panel flush>
          {q.isPending ? <Loading /> : q.isError ? <ErrorBox error={q.error} /> : q.data.length === 0 ? (
            <Empty title="No experiments yet" action={<Link href="/opportunities?status=accepted" className="text-[13px] text-signal underline">See accepted opportunities</Link>}>Accept an opportunity, then draft an experiment from its page.</Empty>
          ) : (
            <Table head={["Experiment", "Status", "Primary metric", "Sample needed", "Created"]}>
              {q.data.map((e) => (
                <tr key={e.id} className="hover:bg-paper">
                  <td className={td}><Link href={`/experiments/${e.id}`} className="font-medium text-ink hover:text-signal">{e.title}</Link></td>
                  <td className={td}><Status value={e.status} /></td>
                  <td className={td}>{e.primary_metric?.metric_name ?? "—"}</td>
                  <td className={`${td} num`}>{e.sample_size ? e.sample_size.total.toLocaleString() : "—"}</td>
                  <td className={td}>{ago(e.created_at)}</td>
                </tr>
              ))}
            </Table>
          )}
        </Panel>
      )}
    </>
  );
}

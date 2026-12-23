"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { NorthStar, Overview } from "@/lib/types";
import { ago, dur, label, pct, usd } from "@/lib/format";
import { Button, Empty, ErrorBox, Loading, PageHeader, Panel, Status, Table, td, useFail } from "@/components/ui";
import { AskBox } from "@/components/ask";
import { WeekBars } from "@/components/charts";
import { useToast } from "@/components/toast";

export default function OverviewPage() {
  const { workspaceId, workspace, can } = useAuth();
  const qc = useQueryClient();
  const router = useRouter();
  const toast = useToast();
  const fail = useFail();
  const ov = useQuery({ queryKey: ["overview", workspaceId], queryFn: () => get<Overview>(`/workspaces/${workspaceId}/overview`), enabled: !!workspaceId, refetchInterval: 15_000 });
  const ns = useQuery({ queryKey: ["north-star", workspaceId], queryFn: () => get<NorthStar>("/metrics/north-star", { workspace_id: workspaceId }), enabled: !!workspaceId });
  const demo = useMutation({
    mutationFn: () => post<{ status: string; counts: Record<string, number> }>(`/workspaces/${workspaceId}/demo-data`),
    onSuccess: (r) => { toast(`Loaded fictional data: ${r.counts.customers} customers, ${r.counts.feedback} feedback records.`); qc.invalidateQueries(); },
    onError: fail,
  });

  if (ov.isPending) return <Loading />;
  if (ov.isError) return <ErrorBox error={ov.error} retry={() => ov.refetch()} />;
  const o = ov.data;
  const empty = o.signals_collected === 0;
  const stats: [string, number, string][] = [
    ["Signals collected", o.signals_collected, "/signals"],
    ["Opportunities", o.opportunities, "/opportunities"],
    ["Decisions waiting", o.pending_decisions, "/opportunities?status=candidate"],
    ["Experiments running", o.active_experiments, "/experiments"],
    ["Approvals waiting", o.pending_approvals, "/experiments?tab=approvals"],
  ];
  return (
    <>
      <PageHeader title={workspace?.name ?? "Overview"} intro="What your customers are saying, what the numbers show, and which decisions are waiting on you."
        actions={(() => {
          const done = o.recent_investigations.find((i) => i.status === "completed" || i.status === "partial");
          return <Button disabled={!done} title={done ? undefined : "Run one investigation first"} onClick={() => done && router.push(`/agents/${done.id}?view=replay`)}>Watch how it works</Button>;
        })()} />

      {empty && (
        <Panel className="mb-6 border-signal/30 bg-signal-soft/40">
          <Empty title="This workspace has no customer signals yet"
            action={<div className="flex flex-wrap gap-2">
              {can("admin") && <Button variant="primary" busy={demo.isPending} onClick={() => demo.mutate()}>Load fictional demo data</Button>}
              <Link href="/signals" className="inline-flex h-9 items-center rounded-md border border-rule bg-surface px-3.5 text-[13px] font-medium">Import a CSV</Link>
              <Link href="/integrations" className="inline-flex h-9 items-center rounded-md border border-rule bg-surface px-3.5 text-[13px] font-medium">Connect a source</Link>
            </div>}>
            Load the fictional dataset to try the full flow, or bring your own feedback and support tickets.
          </Empty>
        </Panel>
      )}

      <div className="mb-6 grid grid-cols-2 gap-px overflow-hidden rounded-md border border-rule bg-rule sm:grid-cols-5">
        {stats.map(([k, v, href]) => (
          <Link key={k} href={href} className="bg-surface px-4 py-3 hover:bg-paper">
            <div className="num text-[26px] font-medium leading-none">{v}</div>
            <div className="mt-1.5 text-xs text-ink-2">{k}</div>
          </Link>
        ))}
      </div>

      <div className="mb-6 grid gap-6 lg:grid-cols-[1.5fr_1fr]">
        <Panel title="Ask a question">
          <AskBox />
        </Panel>
        <Panel title="Evidence-backed decisions per week" action={<span className="num text-xs text-ink-3">{o.webpd_this_week} this week</span>}>
          {ns.data ? <WeekBars data={ns.data.webpd.map((w) => ({ label: w.week_start.slice(5), value: w.count }))} /> : <Loading />}
          <p className="mt-2 text-xs text-ink-3">A decision counts only when every claim behind it cites verified evidence.</p>
        </Panel>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="Recent investigations" flush action={<Link href="/agents" className="text-xs text-signal underline">All activity</Link>}>
          {o.recent_investigations.length === 0 ? <Empty title="No investigations yet">Ask a question above to start one.</Empty> : (
            <ul className="divide-y divide-rule-2">
              {o.recent_investigations.map((i) => (
                <li key={i.id}>
                  <Link href={`/agents/${i.id}`} className="flex items-start justify-between gap-3 px-4 py-3 hover:bg-paper">
                    <div className="min-w-0">
                      <p className="truncate text-[13.5px] font-medium">{i.question}</p>
                      <p className="mt-0.5 text-xs text-ink-3">{ago(i.created_at)} · {dur(i.duration_ms)} · {i.opportunity_count} {i.opportunity_count === 1 ? "opportunity" : "opportunities"}</p>
                    </div>
                    <Status value={i.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Panel>
        <Panel title="Data freshness" flush>
          <Table head={["Source", "Records", "Latest signal", ""]} empty={o.data_freshness.length === 0 ? <Empty title="No sources reporting">Signals appear here once a source has synced.</Empty> : null}>
            {o.data_freshness.map((d) => (
              <tr key={d.source_type}>
                <td className={td}>{label(d.source_type)}</td>
                <td className={`${td} num`}>{d.count}</td>
                <td className={td}>{ago(d.last_signal_at)}</td>
                <td className={td}>{d.stale ? <Status value="stale" /> : <Status value="ok" />}</td>
              </tr>
            ))}
          </Table>
        </Panel>
      </div>

      {ns.data && (
        <Panel title="How the product is performing" className="mt-6" flush>
          <dl className="grid grid-cols-2 gap-px bg-rule-2 sm:grid-cols-4">
            {([
              ["First investigation after setup", ns.data.supporting.time_to_first_investigation_s === null ? "—" : dur(ns.data.supporting.time_to_first_investigation_s * 1000)],
              ["Decisions backed by evidence", pct(ns.data.supporting.evidence_backed_decision_rate)],
              ["Recommendations accepted", pct(ns.data.supporting.recommendation_acceptance_rate)],
              ["Experiments that reached results", pct(ns.data.supporting.experiment_conversion_rate)],
              ["Cost per investigation", usd(ns.data.supporting.cost_per_investigation_usd)],
              ["Investigations run", String(ns.data.supporting.investigations_per_workspace)],
              ["Workflow failure rate", pct(ns.data.supporting.workflow_failure_rate)],
            ] as [string, string][]).map(([k, v]) => (
              <div key={k} className="bg-surface px-4 py-3"><dd className="num text-[18px]">{v}</dd><dt className="text-xs text-ink-3">{k}</dt></div>
            ))}
          </dl>
        </Panel>
      )}
    </>
  );
}

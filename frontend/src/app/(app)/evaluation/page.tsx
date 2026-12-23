"use client";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { EvalRun, EvaluationSummary, Gate } from "@/lib/types";
import { ago, dur, fmtGate, label, pct } from "@/lib/format";
import { Badge, Button, cx, Empty, ErrorBox, Loading, PageHeader, Panel, Status, Table, td, useFail } from "@/components/ui";
import { PassRing } from "@/components/charts";
import { useToast } from "@/components/toast";

function GateTable({ gates }: { gates: Gate[] }) {
  return (
    <Table head={["Measure", "Target", "Result", ""]}>
      {gates.map((g) => (
        <tr key={g.metric}>
          <td className={td}><span className="font-medium">{label(g.metric)}</span>{g.hard_invariant && <Badge tone="alarm" className="ml-2">never allowed</Badge>}<p className="text-xs text-ink-3">{label(g.layer)}</p></td>
          <td className={`${td} num`}>{g.target}</td>
          <td className={`${td} num`}>{fmtGate(g.value, g.unit)}</td>
          <td className={td}>{g.passed === null ? <Badge>{g.value === null ? "not measured" : "baseline"}</Badge> : <Status value={g.passed ? "passed" : "failed"} />}</td>
        </tr>
      ))}
    </Table>
  );
}

export default function EvaluationPage() {
  const { workspaceId, can } = useAuth();
  const qc = useQueryClient(); const toast = useToast(); const fail = useFail();
  const [openRun, setOpenRun] = useState<string | null>(null);
  const sum = useQuery({ queryKey: ["eval-summary", workspaceId], queryFn: () => get<EvaluationSummary>("/evaluation/summary", { workspace_id: workspaceId }), enabled: !!workspaceId });
  const runs = useQuery({
    queryKey: ["eval-runs"], queryFn: () => get<EvalRun[]>("/evaluation/runs"),
    refetchInterval: (query) => (query.state.data?.some((r) => r.status === "queued" || r.status === "running") ? 4000 : false),
  });
  const run = useMutation({
    mutationFn: () => post<{ run_id: string; status: string }>("/evaluation/run", {}),
    onSuccess: () => { toast("Benchmark started. It takes about a minute."); qc.invalidateQueries({ queryKey: ["eval-runs"] }); },
    onError: fail,
  });
  const detail = useQuery({ queryKey: ["eval-run", openRun], queryFn: () => get<EvalRun>(`/evaluation/runs/${openRun}`), enabled: !!openRun });
  const running = runs.data?.some((r) => r.status === "queued" || r.status === "running");
  const latest = sum.data?.latest_run;

  return (
    <>
      <PageHeader title="Evaluation & Quality" intro="A 100-scenario benchmark checks that conclusions are cited, permissions hold, injected instructions are ignored and failed runs recover. Numbers here come from actual runs."
        actions={can("admin") && <Button variant="primary" busy={run.isPending || running} onClick={() => run.mutate()}>{running ? "Benchmark running" : "Run benchmark"}</Button>} />

      {sum.isPending ? <Loading /> : sum.isError ? <ErrorBox error={sum.error} /> : (
        <>
          <Panel title="Live quality in this workspace" className="mb-6">
            {sum.data.live.investigations === 0 ? <p className="text-[13px] text-ink-3">Run an investigation to see live measurements.</p> : (
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div><dd className="num text-[22px]">{sum.data.live.investigations}</dd><dt className="text-xs text-ink-3">Investigations</dt></div>
                <div><dd className="num text-[22px]">{pct(sum.data.live.citation_validity, 1)}</dd><dt className="text-xs text-ink-3">Citations that resolve to verified evidence</dt></div>
                <div><dd className="num text-[22px]">{pct(sum.data.live.claim_support, 1)}</dd><dt className="text-xs text-ink-3">Claims supported by their evidence</dt></div>
                <div><dd className="num text-[22px]">{pct(sum.data.live.avg_confidence, 0)}</dd><dt className="text-xs text-ink-3">Average agent confidence</dt></div>
              </dl>
            )}
          </Panel>

          <div className="mb-6 grid gap-6 lg:grid-cols-[1.5fr_1fr]">
            <Panel title="Release gates" flush action={latest && <span className="text-xs text-ink-3">latest run {ago(latest.finished_at ?? latest.started_at)}</span>}>
              {sum.data.gates.length ? <GateTable gates={sum.data.gates} /> : <Empty title="No benchmark has run yet">{can("admin") ? "Run the benchmark to measure the release gates." : "An admin can run the benchmark."}</Empty>}
            </Panel>
            <Panel title="Scenarios by category" flush>
              {latest?.summary ? (
                <>
                  <div className="flex items-center gap-3 border-b border-rule-2 px-4 py-3"><PassRing value={latest.summary.passed} total={latest.summary.total} /><div><p className="num text-[18px]">{latest.summary.passed}/{latest.summary.total}</p><p className="text-xs text-ink-3">scenarios passed</p></div></div>
                  <ul className="divide-y divide-rule-2">
                    {Object.entries(latest.summary.by_category).map(([c, v]) => (
                      <li key={c} className="flex items-center justify-between px-4 py-2 text-[13px]"><span>{label(c)}</span><span className={cx("num", v.passed < v.total && "font-semibold text-alarm")}>{v.passed}/{v.total}</span></li>
                    ))}
                  </ul>
                </>
              ) : <Empty title="No results yet" />}
            </Panel>
          </div>
        </>
      )}

      <Panel title="Benchmark runs" flush>
        {runs.isPending ? <Loading /> : runs.isError ? <ErrorBox error={runs.error} /> : runs.data.length === 0 ? <Empty title="No runs" /> : (
          <Table head={["Started", "Status", "Passed", "Duration", ""]}>
            {runs.data.map((r) => (
              <tr key={r.id}>
                <td className={td}>{ago(r.started_at)}</td><td className={td}><Status value={r.status} /></td>
                <td className={`${td} num`}>{r.summary ? `${r.summary.passed}/${r.summary.total}` : "—"}</td>
                <td className={`${td} num`}>{r.finished_at ? dur(new Date(r.finished_at).getTime() - new Date(r.started_at).getTime()) : "—"}</td>
                <td className={`${td} text-right`}><Button small onClick={() => setOpenRun(openRun === r.id ? null : r.id)}>{openRun === r.id ? "Hide" : "Scenario results"}</Button></td>
              </tr>
            ))}
          </Table>
        )}
        {openRun && (
          <div className="border-t border-rule px-4 py-3">
            {detail.isPending ? <Loading /> : detail.isError ? <ErrorBox error={detail.error} /> : (
              <>
                <p className="mb-2 text-[13px] text-ink-2">{detail.data.scenario_results?.filter((s) => !s.passed).length ?? 0} failing scenarios.</p>
                <ul className="grid gap-1.5 sm:grid-cols-2">
                  {(detail.data.scenario_results ?? []).sort((a, b) => Number(a.passed) - Number(b.passed) || a.id.localeCompare(b.id)).map((s) => (
                    <li key={s.id} className={cx("rounded border px-2.5 py-1.5 text-[13px]", s.passed ? "border-rule-2" : "border-alarm/40 bg-alarm-soft")}>
                      <span className="num mr-2 font-semibold">{s.id}</span><span className="text-ink-3">{label(s.category)}</span>
                      {!s.passed && <ul className="mt-1 list-disc pl-5 text-xs text-alarm">{s.failures.map((f, i) => <li key={i}>{f}</li>)}</ul>}
                    </li>
                  ))}
                </ul>
              </>
            )}
          </div>
        )}
      </Panel>
    </>
  );
}

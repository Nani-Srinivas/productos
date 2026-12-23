"use client";
import type { LineageNode } from "@/lib/types";

const COLS: LineageNode["type"][] = ["signal", "evidence", "finding", "opportunity", "decision", "experiment"];
const TONE: Record<LineageNode["type"], string> = {
  signal: "fill-paper stroke-ink-3", evidence: "fill-signal-soft stroke-signal", finding: "fill-paper stroke-ink-2",
  opportunity: "fill-signal stroke-signal", decision: "fill-verified-soft stroke-verified", experiment: "fill-caution-soft stroke-caution",
};

/** Layered left-to-right graph: where each decision came from. */
export function Lineage({ nodes, edges }: { nodes: LineageNode[]; edges: { from: string; to: string }[] }) {
  const CAP = 8;
  const cols = COLS.filter((c) => nodes.some((n) => n.type === c));
  const hidden: Record<string, number> = {};
  const colW = 150, rowH = 34, nodeW = 124, nodeH = 24, padTop = 22;
  const pos = new Map<string, { x: number; y: number }>();
  let maxRows = 1;
  cols.forEach((c, ci) => {
    const all = nodes.filter((n) => n.type === c);
    // keep the busiest nodes (most edges) so the picture stays readable when hundreds of signals feed one opportunity
    const deg = (id: string) => edges.filter((e) => e.from === id || e.to === id).length;
    const list = all.length > CAP ? [...all].sort((a, b) => deg(b.id) - deg(a.id)).slice(0, CAP) : all;
    if (all.length > CAP) hidden[c] = all.length - CAP;
    maxRows = Math.max(maxRows, list.length + (hidden[c] ? 1 : 0));
    list.forEach((n, ri) => pos.set(n.id, { x: ci * colW, y: padTop + ri * rowH }));
  });
  const h = padTop + maxRows * rowH, w = cols.length * colW - (colW - nodeW);
  return (
    <div className="overflow-x-auto">
      <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} role="img" aria-label="Lineage from signals to experiments" className="min-w-full">
        {cols.map((c, ci) => <text key={c} x={ci * colW} y={11} className="fill-ink-3 text-[10px]">{c}s</text>)}
        {edges.map((e, i) => {
          const a = pos.get(e.from), b = pos.get(e.to);
          if (!a || !b) return null;
          const x1 = a.x + nodeW, y1 = a.y + nodeH / 2, x2 = b.x, y2 = b.y + nodeH / 2, mx = (x1 + x2) / 2;
          return <path key={i} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`} fill="none" className="stroke-rule" strokeWidth="1.2" />;
        })}
        {cols.map((c, ci) => hidden[c] ? <text key={"h" + c} x={ci * colW + 4} y={padTop + (maxRows - 1) * rowH + 16} className="fill-ink-3 text-[10.5px]">+{hidden[c]} more {c}s</text> : null)}
        {nodes.filter((n) => pos.has(n.id)).map((n) => {
          const p = pos.get(n.id)!;
          return (
            <g key={n.id} transform={`translate(${p.x},${p.y})`}>
              <title>{n.label}</title>
              <rect width={nodeW} height={nodeH} rx={3} className={TONE[n.type]} strokeWidth="1" />
              <text x={7} y={16} className={`text-[10.5px] ${n.type === "opportunity" ? "fill-white" : "fill-ink"}`}>{n.label.length > 20 ? n.label.slice(0, 19) + "…" : n.label}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

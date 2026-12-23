"use client";
import { cx } from "./ui";

/** Weekly bars with the latest week highlighted. */
export function WeekBars({ data }: { data: { label: string; value: number }[] }) {
  const max = Math.max(1, ...data.map((d) => d.value));
  const w = 22, gap = 6, h = 84;
  return (
    <svg viewBox={`0 0 ${data.length * (w + gap)} ${h + 18}`} className="w-full" role="img" aria-label={`Evidence-backed decisions per week, latest ${data.at(-1)?.value ?? 0}`}>
      {data.map((d, i) => {
        const bh = Math.max(d.value ? 3 : 1, (d.value / max) * h);
        const last = i === data.length - 1;
        return (
          <g key={i} transform={`translate(${i * (w + gap)},0)`}>
            <rect y={h - bh} width={w} height={bh} rx={2} className={last ? "fill-signal" : "fill-rule"} />
            {d.value > 0 && <text x={w / 2} y={h - bh - 3} textAnchor="middle" className="fill-ink-2 text-[8px]">{d.value}</text>}
            {(i % 3 === 0 || last) && <text x={w / 2} y={h + 12} textAnchor="middle" className="fill-ink-3 text-[7px]">{d.label}</text>}
          </g>
        );
      })}
    </svg>
  );
}

export function ScoreBar({ value, className }: { value: number; className?: string }) {
  return (
    <div className={cx("flex items-center gap-2", className)}>
      <div className="h-1.5 w-20 rounded-full bg-rule-2"><div className="h-full rounded-full bg-signal" style={{ width: `${Math.min(100, value)}%` }} /></div>
      <span className="num w-9 text-right font-semibold">{value.toFixed(0)}</span>
    </div>
  );
}

/** Funnel steps as proportional bars (used for settings preview). */
export function PassRing({ value, total }: { value: number; total: number }) {
  const r = 15, c = 2 * Math.PI * r, f = total ? value / total : 0;
  return (
    <svg viewBox="0 0 40 40" className="size-10" role="img" aria-label={`${value} of ${total}`}>
      <circle cx="20" cy="20" r={r} fill="none" strokeWidth="5" className="stroke-rule-2" />
      <circle cx="20" cy="20" r={r} fill="none" strokeWidth="5" strokeDasharray={`${f * c} ${c}`} transform="rotate(-90 20 20)" className={f === 1 ? "stroke-verified" : "stroke-caution"} />
    </svg>
  );
}

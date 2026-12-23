"use client";
import Link from "next/link";
import { createContext, useContext, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { AgentRun, InvestigationDetail, ToolExecution } from "@/lib/types";
import { dur, label, pct } from "@/lib/format";
import { Badge, cx, Status } from "./ui";

/* ------------------------------------------------------------------------------------------------
   Replay of a recorded investigation. Everything on screen comes from the stored run: agent start and
   end times, each tool call with its duration and result, the plan, the gate checks. Time is scaled by
   one constant factor (shown on screen), except the wait in the queue, which is shortened when long.
-------------------------------------------------------------------------------------------------- */

type Pt = { x: number; y: number };
const SPECIALISTS = ["customer_voice", "analytics", "technical_context", "market_intelligence"] as const;
type Spec = (typeof SPECIALISTS)[number];
const NAME: Record<string, string> = {
  customer_voice: "Customer voice", analytics: "Product analytics", technical_context: "Technical context", market_intelligence: "Market intelligence",
  orchestrator: "Orchestrator", opportunity_experiment: "Opportunity synthesis", policy_gate: "Evidence & policy gate",
};

/* ---------- themes: the picture is drawn from one palette, so light and dark are the same drawing ---------- */
export interface Theme {
  dark: boolean; page: string; canvas: string; dot: string; ink: string; grey: string; rule: string; surface: string;
  onInk: string; onColor: string; green: string; amber: string; red: string; signal: string; agent: Record<Spec, string>;
  zones: { fill: string; stroke: string }[]; track: string; redSoft: string; amberSoft: string; wire: string;
  head: string; headText: string; okText: string; halo: string;
  pill: string; pillBorder: string; accent: string; toggleOn: string; hover: string; vars: Record<string, string>;
}
export const LIGHT: Theme = {
  dark: false, page: "#f3f5f4", canvas: "#ffffff", dot: "#dfe5e8", ink: "#16202b", grey: "#6b7885", rule: "#d9dfe2", surface: "#ffffff",
  onInk: "#ffffff", onColor: "#ffffff", green: "#1b7a58", amber: "#8f5a0a", red: "#b42318", signal: "#2a3fd1",
  agent: { customer_voice: "#2a3fd1", analytics: "#0e8a7d", technical_context: "#c2570c", market_intelligence: "#8a3fa0" },
  zones: [{ fill: "#f3f5f4", stroke: "#d9dfe2" }, { fill: "#f1f3fd", stroke: "#c9d0f5" }, { fill: "#eceff1", stroke: "#b9c2c9" }, { fill: "#eef7f2", stroke: "#bfe0d1" }],
  track: "#e9edef", redSoft: "#fce8e6", amberSoft: "#fbf0db", wire: "#c3cbd0", head: "#16202b", headText: "#ffffff", okText: "#7ee0b3", halo: "#ffffff",
  pill: "#ffffff", pillBorder: "#d9dfe2", accent: "#2a3fd1", toggleOn: "#e9edef", hover: "rgba(22,32,43,0.07)", vars: {},
};
export const DARK: Theme = {
  dark: true, page: "#000000", canvas: "#0c0c0c", dot: "#1c1c1c", ink: "#ececec", grey: "#a0a0a0", rule: "#333333", surface: "#1a1a1a",
  onInk: "#0d0d0d", onColor: "#08120c", green: "#4ade80", amber: "#fbbf24", red: "#f87171", signal: "#8b9bff",
  agent: { customer_voice: "#8b9bff", analytics: "#2dd4bf", technical_context: "#fb923c", market_intelligence: "#c084fc" },
  zones: [{ fill: "#141414", stroke: "#2b2b2b" }, { fill: "#11142a", stroke: "#2b3466" }, { fill: "#161616", stroke: "#505050" }, { fill: "#0b1a12", stroke: "#1f4d37" }],
  track: "#333333", redSoft: "#3a1b1b", amberSoft: "#3a2e10", wire: "#3d3d3d", head: "#e8e8e8", headText: "#0d0d0d", okText: "#15803d", halo: "#0c0c0c",
  pill: "#212121", pillBorder: "#333333", accent: "#3b6cff", toggleOn: "#3a3a3a", hover: "rgba(255,255,255,0.09)",
  vars: {
    "--color-paper": "#171717", "--color-surface": "#171717", "--color-ink": "#ececec", "--color-ink-2": "#b8b8b8", "--color-ink-3": "#8f8f8f",
    "--color-rule": "#2f2f2f", "--color-rule-2": "#262626", "--color-signal": "#8b9bff", "--color-signal-soft": "#1d2142",
    "--color-verified": "#4ade80", "--color-verified-soft": "#0f2a1c", "--color-caution": "#fbbf24", "--color-caution-soft": "#2e2410",
    "--color-alarm": "#f87171", "--color-alarm-soft": "#2e1616",
  },
};
const ThemeCtx = createContext<Theme>(DARK);
const useTheme = () => useContext(ThemeCtx);
export const THEME_KEY = "productos.replay.theme";
/** CSS variables that re-theme every Tailwind-styled child (buttons, badges, panels) to match the palette. */
export const themeStyle = (th: Theme): CSSProperties => ({ ...th.vars, "--hov": th.hover, color: th.ink, colorScheme: th.dark ? "dark" : "light" }) as CSSProperties;

const CY = 322;
const LANE_Y: Record<Spec, number> = { customer_voice: 120, analytics: 255, technical_context: 390, market_intelligence: 525 };
const P = {
  you: { x: 64, y: 190 }, worker: { x: 64, y: 455 }, orch: { x: 185, y: CY },
  spec: Object.fromEntries(SPECIALISTS.map((a) => [a, { x: 345, y: LANE_Y[a] }])) as Record<Spec, Pt>,
  synth: { x: 745, y: CY }, gate: { x: 872, y: CY }, result: { x: 1054, y: CY },
};
const SERVER: Record<Spec, { name: string; blurb: string }> = {
  customer_voice: { name: "customer_data", blurb: "feedback and support tickets" },
  analytics: { name: "product_analytics", blurb: "events, funnels and cohorts" },
  technical_context: { name: "engineering", blurb: "issues, pull requests, releases" },
  market_intelligence: { name: "market_intelligence", blurb: "approved market sources" },
};
const BOX_X = 452, BOX_W = 190, CHIP_X = BOX_X + 12, CHIP_W = 166, MAX_CHIPS = 3, BUS_X = 657;
const boxH = (n: number, hidden: number) => 30 + Math.max(1, Math.min(n, MAX_CHIPS)) * 24 + (hidden ? 16 : 0) + 8;
const boxTop = (a: Spec, n: number, hidden: number) => LANE_Y[a] - boxH(n, hidden) / 2;
const chipPos = (a: Spec, k: number, n: number, hidden: number): Pt => ({ x: CHIP_X + CHIP_W / 2, y: boxTop(a, n, hidden) + 30 + k * 24 + 12 });
const busPts = (a: Spec): Pt[] => {
  const y = LANE_Y[a], gap = y < CY ? 187 : 457;
  return [{ x: P.spec[a].x + 52, y }, { x: 420, y }, { x: 420, y: gap }, { x: BUS_X, y: gap }, { x: BUS_X, y: CY }, { x: P.synth.x - 58, y: CY }];
};
function polyAt(pts: Pt[], t: number): Pt {
  const seg = pts.slice(1).map((p, i) => Math.hypot(p.x - pts[i].x, p.y - pts[i].y));
  let d = seg.reduce((s, v) => s + v, 0) * t;
  for (let i = 0; i < seg.length; i++) {
    if (d <= seg[i] || i === seg.length - 1) { const u = seg[i] ? Math.min(1, d / seg[i]) : 1; return { x: pts[i].x + (pts[i + 1].x - pts[i].x) * u, y: pts[i].y + (pts[i + 1].y - pts[i].y) * u }; }
    d -= seg[i];
  }
  return pts[pts.length - 1];
}

/* ---------- geometry ---------- */
function cubic(a: Pt, b: Pt, t: number): Pt {
  const dx = (b.x - a.x) * 0.5, c1 = { x: a.x + dx, y: a.y }, c2 = { x: b.x - dx, y: b.y }, u = 1 - t;
  return { x: u * u * u * a.x + 3 * u * u * t * c1.x + 3 * u * t * t * c2.x + t * t * t * b.x, y: u * u * u * a.y + 3 * u * u * t * c1.y + 3 * u * t * t * c2.y + t * t * t * b.y };
}
function path(a: Pt, b: Pt): string {
  const dx = (b.x - a.x) * 0.5;
  return `M${a.x},${a.y} C${a.x + dx},${a.y} ${b.x - dx},${b.y} ${b.x},${b.y}`;
}

/* ---------- timeline ---------- */
interface Iv { s: number; e: number }
type TokKey = "ink" | "green" | "red" | "signal" | Spec;
interface Token { a: Pt; b: Pt; t0: number; dur: number; color: TokKey; pts?: Pt[] }
interface Ev { t: number; text: string; tone: "neutral" | "ok" | "warn" | "bad"; who?: string }
interface Chip { tool: ToolExecution; iv: Iv; pos: Pt }
export interface Timeline {
  scale: number; T: number; travel: number; qWaitMs: number; qShortened: boolean;
  run: Record<string, { r: AgentRun; iv: Iv } | undefined>;
  chips: Record<Spec, Chip[]>; hidden: Record<Spec, number>;
  worker: Iv; you: Iv; gate: Iv; synth: Iv; resultAt: number; tokens: Token[]; events: Ev[];
}

const num = (s: string | null | undefined): number => (s ? new Date(s).getTime() : NaN);

function build(d: InvestigationDetail): Timeline {
  const created = num(d.created_at);
  const started = Number.isFinite(num(d.started_at)) ? num(d.started_at) : created;
  const ends = d.agent_runs.map((r) => (Number.isFinite(num(r.finished_at)) ? num(r.finished_at) : num(r.started_at) + (r.duration_ms ?? 0)));
  const runTotal = Math.max(1, Number.isFinite(num(d.finished_at)) ? num(d.finished_at) - started : 0, ...ends.filter(Number.isFinite).map((e) => e - started));
  const qWaitMs = Math.max(0, started - created);
  const qRaw = Math.min(qWaitMs, runTotal * 0.3);
  const scale = Math.min(80, Math.max(0.02, 22000 / (runTotal + qRaw)));
  const travel = 700 / scale;
  const qEff = Math.max(Math.min(qRaw, 1800 / scale), 450 / scale);
  const base = 2.8 * travel + qEff;
  const rel = (x: string | null | undefined, fb = 0) => (Number.isFinite(num(x)) ? Math.max(0, num(x) - started) : fb) + base;

  const run: Timeline["run"] = {};
  for (const r of d.agent_runs) {
    const s = rel(r.started_at), e = Math.max(s + 1, Number.isFinite(num(r.finished_at)) ? rel(r.finished_at) : s + (r.duration_ms ?? 1));
    run[r.agent_name] = { r, iv: { s, e } };
  }

  const chips = { customer_voice: [], analytics: [], technical_context: [], market_intelligence: [] } as Record<Spec, Chip[]>;
  const hidden = { customer_voice: 0, analytics: 0, technical_context: 0, market_intelligence: 0 } as Record<Spec, number>;
  const byAgent: Record<string, ToolExecution[]> = {};
  for (const t of [...d.tool_executions].sort((a, b) => num(a.created_at) - num(b.created_at))) (byAgent[t.agent_name ?? "orchestrator"] ??= []).push(t);
  for (const a of SPECIALISTS) {
    const list = byAgent[a] ?? [], agent = run[a];
    hidden[a] = Math.max(0, list.length - MAX_CHIPS);
    list.forEach((tool, k) => {
      if (k >= MAX_CHIPS) return;
      const aS = agent?.iv.s ?? base, end = Math.max(aS + 1, rel(tool.created_at));
      const iv = { s: Math.max(aS, end - Math.max(tool.duration_ms, 1)), e: end };
      if (iv.e - iv.s < 1) iv.e = iv.s + 1;
      chips[a].push({ tool, iv, pos: chipPos(a, k, list.length, hidden[a]) });
      if (agent && iv.e > agent.iv.e) agent.iv.e = iv.e;
    });
  }

  const specEnd = Math.max(base, ...SPECIALISTS.map((a) => run[a]?.iv.e ?? 0));
  const synthRun = run.opportunity_experiment, gateRun = run.policy_gate;
  const synth = synthRun?.iv ?? { s: specEnd + travel, e: specEnd + travel * 2 };
  const gate = gateRun?.iv ?? { s: synth.e + travel, e: synth.e + travel * 2 };
  const resultAt = gate.e + travel;
  const T = resultAt + 1500 / scale;
  const worker = { s: travel * 1.4, e: travel * 1.4 + qEff }, you = { s: 0, e: travel * 1.4 };

  const tokens: Token[] = [];
  const tok = (a: Pt, b: Pt, t0: number, color: TokKey, mul = 1, pts?: Pt[]) => tokens.push({ a, b, t0: Math.max(0, t0), dur: travel * mul, color, pts });
  tok({ x: P.you.x, y: P.you.y + 32 }, { x: P.worker.x, y: P.worker.y - 32 }, 0, "ink", 1.4);
  tok({ x: P.worker.x + 32, y: P.worker.y }, { x: P.orch.x - 36, y: P.orch.y }, worker.e, "ink", 1.4);
  const orchEnd = run.orchestrator?.iv.e ?? base;
  for (const a of SPECIALISTS) {
    const ag = run[a];
    if (!ag) continue;
    tok({ x: P.orch.x + 38, y: P.orch.y }, { x: P.spec[a].x - 52, y: P.spec[a].y }, Math.max(orchEnd, ag.iv.s - travel), a);
    chips[a].forEach((c) => {
      tok({ x: P.spec[a].x + 52, y: P.spec[a].y }, { x: CHIP_X, y: c.pos.y }, c.iv.s - travel * 0.5, a, 0.5);
      tok({ x: CHIP_X, y: c.pos.y }, { x: P.spec[a].x + 52, y: P.spec[a].y }, c.iv.e, a, 0.5);
    });
    const bus = busPts(a);
    tok(bus[0], bus[bus.length - 1], ag.iv.e, a, 2, bus);
  }
  tok({ x: P.synth.x + 58, y: P.synth.y }, { x: P.gate.x - 38, y: P.gate.y }, synth.e, "signal", 0.8);
  tok({ x: P.gate.x + 38, y: P.gate.y }, { x: P.result.x - 105, y: P.result.y }, gate.e, d.gate && !d.gate.passed ? "red" : "green", 0.8);

  /* narration: the same story as text, in time order */
  const events: Ev[] = [];
  const ev = (t: number, text: string, tone: Ev["tone"] = "neutral", who?: string) => events.push({ t, text, tone, who });
  ev(0, `You asked: “${d.question}”`);
  ev(worker.e, qWaitMs > 50 ? `The background worker picked up the job after ${dur(qWaitMs)} in the queue${qEff < qWaitMs ? " (wait shortened in the replay)" : ""}.` : "A background worker picked up the job straight away.");
  const plan = d.plan;
  const orchRun = run.orchestrator;
  if (orchRun) ev(orchRun.iv.e, `The orchestrator agent planned ${plan?.tasks.length ?? "the"} tasks in ${plan?.mode === "claim_check" ? "claim-check" : "standard"} mode.`, "neutral", "orchestrator");
  for (const a of SPECIALISTS) {
    const ag = run[a];
    if (!ag) continue;
    const obj = plan?.tasks.find((t) => t.agent === a)?.objective;
    ev(ag.iv.s, `${NAME[a]} agent started${obj ? `: ${obj}` : "."}`, "neutral", a);
    for (const c of chips[a]) {
      const ok = c.tool.status === "succeeded";
      ev(c.iv.e, `${NAME[a]} called the tool ${c.tool.tool_name} on the ${c.tool.server} MCP server (${c.tool.permission.replace("_", " ")}): ${c.tool.status} in ${dur(c.tool.duration_ms)}${c.tool.error ? `. ${c.tool.error}` : ""}`, ok ? "neutral" : "bad", a);
    }
    ev(ag.iv.e, `${NAME[a]} ${ag.r.status}. ${ag.r.summary}`, ag.r.status === "completed" ? "ok" : ag.r.status === "failed" ? "bad" : "warn", a);
  }
  if (synthRun) ev(synth.e, `Opportunity synthesis: ${synthRun.r.summary}`, "ok", "opportunity_experiment");
  if (d.gate) {
    const failed = d.gate.checks.filter((c) => !c.passed);
    ev(gate.e, d.gate.passed ? `The gate passed all ${d.gate.checks.length} checks: citations, claims, permissions and tenant scope.` : `The gate blocked the result: ${failed.map((c) => label(c.name)).join(", ")}.`, d.gate.passed ? "ok" : "bad", "policy_gate");
  }
  ev(resultAt, d.claim_assessment ? `Claim verdict: ${label(d.claim_assessment.verdict)}.` : `${d.opportunities.length} ranked ${d.opportunities.length === 1 ? "opportunity" : "opportunities"} ready for your decision. Nothing was written anywhere.`, "ok");
  events.sort((a, b) => a.t - b.t);

  return { scale, T, travel, qWaitMs, qShortened: qEff < qWaitMs, run, chips, hidden, worker, you, gate, synth, resultAt, tokens, events };
}


/* ---------- pictures without a finished recording: idle (nothing asked yet) and live (asked, still running) ----------
   Both are frozen frames: every node's state is fixed by an interval that is either always on, already over, or never. */
const OFF: Iv = { s: Infinity, e: Infinity }, ACT: Iv = { s: 0, e: Infinity }, DONE: Iv = { s: 0, e: 1 };
export const FROZEN_NOW = 1000;
const emptyTimeline = (): Timeline => ({
  scale: 1, T: 1, travel: 700, qWaitMs: 0, qShortened: false, run: {},
  chips: { customer_voice: [], analytics: [], technical_context: [], market_intelligence: [] },
  hidden: { customer_voice: 0, analytics: 0, technical_context: 0, market_intelligence: 0 },
  worker: OFF, you: OFF, gate: OFF, synth: OFF, resultAt: Infinity, tokens: [], events: [],
});
/** Everything waiting, nothing running: the default look of a new chat. */
export const IDLE_TL: Timeline = emptyTimeline();

/** An investigation with nothing in it, so the picture can be drawn before anything has been asked. */
export function blankDetail(question = ""): InvestigationDetail {
  return {
    id: "", question, status: "queued", created_at: new Date(0).toISOString(), started_at: null, finished_at: null, duration_ms: null, opportunity_count: 0,
    plan: null, agent_runs: [], tool_executions: [], findings: [], opportunities: [], claim_assessment: null, limitations: [], gate: null,
    stats: { tool_calls: 0, agents_completed: 0, agents_total: 0, opportunities: 0, tokens_used: 0, cost_usd: 0 }, error: null,
  };
}

/** What is known while the run is still going: the queue, then whichever agents and tool calls the server has recorded so far. */
export function liveTimeline(d: InvestigationDetail | null, status: "queued" | "running"): Timeline {
  const tl = emptyTimeline();
  tl.you = DONE;
  tl.worker = status === "queued" ? ACT : DONE;
  if (status === "queued") return tl;
  const stub = (name: string): AgentRun => ({ id: name, agent_name: name, status: "running", summary: "", duration_ms: null, tool_calls: 0, confidence: null, started_at: "", finished_at: null, limitations: [] });
  for (const r of d?.agent_runs ?? []) tl.run[r.agent_name] = { r, iv: r.status === "running" ? ACT : DONE };
  const orch = tl.run.orchestrator ?? (tl.run.orchestrator = { r: stub("orchestrator"), iv: ACT });
  if (orch.iv === DONE) for (const t of d?.plan?.tasks ?? []) if (!tl.run[t.agent]) tl.run[t.agent] = { r: stub(t.agent), iv: ACT };
  tl.synth = tl.run.opportunity_experiment?.iv ?? OFF;
  tl.gate = tl.run.policy_gate?.iv ?? OFF;
  const by: Record<string, ToolExecution[]> = {};
  for (const t of d?.tool_executions ?? []) (by[t.agent_name ?? ""] ??= []).push(t);
  for (const a of SPECIALISTS) {
    const list = by[a] ?? [];
    tl.hidden[a] = Math.max(0, list.length - MAX_CHIPS);
    list.slice(0, MAX_CHIPS).forEach((tool, k) => tl.chips[a].push({ tool, iv: DONE, pos: chipPos(a, k, list.length, tl.hidden[a]) }));
  }
  return tl;
}

/* ---------- drawing helpers ---------- */
type St = "idle" | "active" | "done";
const stateOf = (iv: Iv | undefined, now: number): St => (!iv || now < iv.s ? "idle" : now < iv.e ? "active" : "done");
const statusColor = (th: Theme, s: string | undefined) => (s === "completed" || s === "passed" ? th.green : s === "partial" ? th.amber : s === "failed" ? th.red : th.grey);

function Mark({ x, y, status }: { x: number; y: number; status: string | undefined }) {
  const th = useTheme();
  const c = statusColor(th, status), glyph = status === "completed" || status === "passed" ? "✓" : status === "failed" ? "✕" : status === "skipped" ? "–" : "!";
  return <g transform={`translate(${x},${y})`}><circle r={9} fill={c} stroke={th.surface} strokeWidth={2} /><text textAnchor="middle" y={4} fontSize={11} fill={th.onColor} fontWeight={700}>{glyph}</text></g>;
}
function Node({ at, st, children, onSelect, name, dim }: { at: Pt; st: St; children: ReactNode; onSelect?: () => void; name: string; dim?: boolean }) {
  return (
    <g transform={`translate(${at.x},${at.y})`} opacity={st === "idle" ? 0.4 : dim ? 0.45 : 1} style={{ transition: "opacity 200ms" }}
      role={onSelect ? "button" : undefined} tabIndex={onSelect ? 0 : undefined} aria-label={`${name}, ${st === "idle" ? "waiting" : st === "active" ? "working" : "finished"}`}
      onClick={onSelect} onKeyDown={(e) => { if (onSelect && (e.key === "Enter" || e.key === " ")) { e.preventDefault(); onSelect(); } }} className={onSelect ? "cursor-pointer outline-none focus-visible:[&_.focus]:stroke-signal" : undefined}>
      {children}
    </g>
  );
}
function Caption({ y, text, color, size = 11.5, weight = 600 }: { y: number; text: string; color?: string; size?: number; weight?: number }) {
  const th = useTheme();
  return <text y={y} textAnchor="middle" fontSize={size} fontWeight={weight} fill={color ?? th.ink}>{text}</text>;
}
function wrap2(s: string, n = 19): [string, string] {
  if (s.length <= n) return [s, ""];
  const cut = s.lastIndexOf(" ", n);
  const i = cut > 8 ? cut : n;
  return [s.slice(0, i), clip(s.slice(i).trim(), n)];
}
const clip = (s: string, n: number) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

export const I = { // small control icons, drawn on a 20px grid
  play: <path d="M7 4.5v11l9-5.5z" fill="currentColor" />,
  pause: <><rect x="5.5" y="4.5" width="3.2" height="11" rx="1" fill="currentColor" /><rect x="11.3" y="4.5" width="3.2" height="11" rx="1" fill="currentColor" /></>,
  restart: <path d="M4 10a6 6 0 1 0 2-4.5M4 3.5v3.5h3.5" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />,
  skip: <><path d="M5 4.5v11l8-5.5z" fill="currentColor" /><rect x="14" y="4.5" width="2.2" height="11" rx="1" fill="currentColor" /></>,
  full: <path d="M4 8V4h4M16 8V4h-4M4 12v4h4M16 12v4h-4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />,
  exit: <path d="M8 4v4H4M12 4v4h4M8 16v-4H4M12 16v-4h4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />,
  moon: <path d="M16 12.5A6.5 6.5 0 0 1 7.5 4 6.5 6.5 0 1 0 16 12.5z" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" />,
  sun: <><circle cx="10" cy="10" r="3.3" fill="none" stroke="currentColor" strokeWidth="1.7" /><path d="M10 2.5v2M10 15.5v2M2.5 10h2M15.5 10h2M4.7 4.7l1.4 1.4M13.9 13.9l1.4 1.4M4.7 15.3l1.4-1.4M13.9 6.1l1.4-1.4" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" /></>,
};
export const Icon = ({ children, size = 20 }: { children: ReactNode; size?: number }) => <svg viewBox="0 0 20 20" width={size} height={size} aria-hidden>{children}</svg>;

/* ---------- component ---------- */
/**
 * variant "page": the full investigation replay (explanations, legend, panels).
 * variant "stage": just the picture plus a one-line caption, for the chat screen.
 * frozen: draw this still frame instead of the recording (idle or live). dark: theme chosen by the parent.
 * fit: (stage only) never grow taller than the screen, so the page needs no scrolling.
 */
export function Replay({ d, variant = "page", frozen, dark: darkProp, fit }: { d: InvestigationDetail; variant?: "page" | "stage"; frozen?: Timeline; dark?: boolean; fit?: boolean }) {
  const stage = variant === "stage";
  const tl = useMemo(() => frozen ?? build(d), [d, frozen]);
  const reduced = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const [now, setNow] = useState(frozen ? FROZEN_NOW : reduced ? tl.T : 0);
  const [playing, setPlaying] = useState(!reduced && !frozen);
  const [speed, setSpeed] = useState(1);
  const [sel, setSel] = useState<string | null>(null);
  const [darkState, setDark] = useState(true);
  const dark = darkProp ?? darkState;
  const [full, setFull] = useState(false);
  const nowRef = useRef(now);
  nowRef.current = now;
  const th = dark ? DARK : LIGHT;

  useEffect(() => { try { if (localStorage.getItem(THEME_KEY) === "light") setDark(false); } catch { /* storage unavailable: keep the default */ } }, []);
  const pick = (v: boolean) => { setDark(v); try { localStorage.setItem(THEME_KEY, v ? "dark" : "light"); } catch { /* not persisted */ } };
  useEffect(() => {
    if (!full) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setFull(false); };
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    window.addEventListener("keydown", onKey);
    return () => { window.removeEventListener("keydown", onKey); document.body.style.overflow = prev; };
  }, [full]);

  useEffect(() => {
    if (!playing) return;
    let last = performance.now(), raf = 0;
    const tick = (t: number) => {
      const next = nowRef.current + ((t - last) / tl.scale) * speed;
      last = t;
      if (next >= tl.T) { setNow(tl.T); setPlaying(false); return; }
      setNow(next);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, speed, tl]);

  const replaySec = (now * tl.scale) / 1000, totalSec = (tl.T * tl.scale) / 1000;
  const fmt = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
  const realMs = d.duration_ms ?? 0;
  const ratio = tl.scale >= 1 ? `slowed down ${tl.scale.toFixed(tl.scale < 10 ? 1 : 0)}×` : `sped up ${(1 / tl.scale).toFixed(1)}×`;
  const visible = tl.events.filter((e) => e.t <= now);
  const top = [...d.opportunities].sort((a, b) => b.score - a.score)[0];
  const finished = now >= tl.resultAt;
  const rows = d.claim_assessment ? 0 : Math.min(3, Math.max(1, d.opportunities.length));
  const yG = d.claim_assessment ? 52 : -84 + rows * 58 + 8;
  const cardBottom = finished ? yG + 58 : 60;
  const mock = d.stats.tokens_used === 0;

  const selRun = sel && tl.run[sel] ? tl.run[sel] : undefined;
  const selMcp = sel?.startsWith("mcp:") ? (sel.slice(4) as Spec) : undefined;
  const selChip = sel?.startsWith("tool:") ? SPECIALISTS.flatMap((a) => tl.chips[a]).find((c) => c.tool.id === sel.slice(5)) : undefined;

  const agentState = (k: string) => stateOf(tl.run[k]?.iv, now);
  const tokColor = (k: TokKey) => (k === "ink" ? th.ink : k === "green" ? th.green : k === "red" ? th.red : k === "signal" ? th.signal : th.agent[k]);
  const toggle = () => { if (now >= tl.T) setNow(0); setPlaying((p) => !p); };
  const zones = [
    { x: 8, w: 112, title: "Request", sub: ["Your question", "and the queue"] },
    { x: 126, w: 314, title: "Multi-agent system", sub: ["Agents that plan and decide"] },
    { x: 446, w: 204, title: "MCP servers", sub: ["The only way to reach data"] },
    { x: 664, w: 518, title: "Synthesis, checks and your decision", sub: ["Scoring is plain code, not a model"] },
  ];
  const wrapStyle = { ...th.vars, "--hov": th.hover, background: stage ? "transparent" : th.page, color: th.ink, colorScheme: th.dark ? "dark" : "light", borderColor: th.dark ? "#262626" : th.rule } as CSSProperties;
  const pillBtn = "grid size-9 shrink-0 place-items-center rounded-full transition-colors hover:bg-(--hov)";

  return (
    <ThemeCtx.Provider value={th}>
      <div style={wrapStyle} className={stage ? undefined : cx(full ? "fixed inset-0 z-50 overflow-y-auto p-4 sm:p-6" : "rounded-2xl border p-3 sm:p-5")} data-replay-theme={dark ? "dark" : "light"}>
        <div className={cx("flex flex-col gap-4", full && "mx-auto min-h-full max-w-[1600px]")}>
          {/* header */}
          <div className={cx("flex flex-wrap items-center justify-between gap-3", stage && "hidden!")}>
            <div className="flex min-w-0 items-center gap-3">
              <span className="grid size-8 shrink-0 place-items-center rounded-full text-[13px] font-bold" style={{ background: th.ink, color: th.onInk }} aria-hidden>P</span>
              <div className="min-w-0">
                <h3 className="text-[14px] font-semibold leading-tight">Replay of this investigation</h3>
                {full && <p className="max-w-[60ch] truncate text-xs text-ink-3">{d.question}</p>}
              </div>
            </div>
            <div className="flex items-center gap-2">
              <div role="group" aria-label="Colour theme" className="flex rounded-full p-0.5" style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }}>
                {([[true, "Dark", I.moon], [false, "Light", I.sun]] as const).map(([v, name, icon]) => (
                  <button key={name} type="button" aria-pressed={dark === v} onClick={() => pick(v)} className="flex h-7 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors"
                    style={{ background: dark === v ? th.toggleOn : "transparent", color: dark === v ? th.ink : th.grey }}><Icon size={14}>{icon}</Icon>{name}</button>
                ))}
              </div>
              <button type="button" onClick={() => setFull((f) => !f)} className="flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors hover:bg-(--hov)"
                style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }} aria-label={full ? "Exit full screen" : "Full screen"}>
                <Icon size={14}>{full ? I.exit : I.full}</Icon>{full ? "Exit" : "Full screen"}
              </button>
            </div>
          </div>

          <p className={cx("rounded-xl bg-paper px-4 py-2.5 text-[12.5px] text-ink-2", stage && "hidden!")}>
            Replay of the recorded run: {dur(realMs)} in real time, {ratio}. Every step comes from what was stored, and tool calls keep their order and relative lengths.
            {tl.qShortened && ` The ${dur(tl.qWaitMs)} wait in the queue is shortened.`}
            {mock && " This run used the built-in mock provider, so no AI model was called: the tool calls, checks and numbers are real, the summaries are templated."}
          </p>

          <div className={cx("overflow-x-auto", !stage && "rounded-2xl border")} style={{ background: stage ? "transparent" : th.canvas, borderColor: th.dark ? "#262626" : th.rule }}>
            <svg viewBox="0 0 1190 600" className={cx("mx-auto w-full min-w-[980px]", stage && fit && "max-h-[calc(100vh-281px)] lg:max-h-[calc(100vh-235px)]")} style={full ? { maxHeight: "calc(100vh - 230px)" } : undefined} role="group" aria-label="Animated replay of the investigation. A text version follows below.">
              <defs>
                <pattern id="rp-dots" width="18" height="18" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill={th.dot} /></pattern>
              </defs>

              {/* zones: what each layer of the system is */}
              {zones.map((z, i) => (
                <g key={z.title}>
                  <rect x={z.x} y={8} width={z.w} height={582} rx={16} fill={th.zones[i].fill} stroke={th.zones[i].stroke} strokeDasharray={z.title === "MCP servers" ? "5 4" : undefined} />
                  <rect x={z.x} y={8} width={z.w} height={582} rx={16} fill="url(#rp-dots)" />
                  <text x={z.x + 12} y={28} fontSize={11.5} fontWeight={700} fill={th.ink}>{z.title}</text>
                  {z.sub.map((s, k) => <text key={s} x={z.x + 12} y={42 + k * 12} fontSize={10} fill={th.grey}>{s}</text>)}
                </g>
              ))}

              {/* faint static wiring */}
              <g fill="none" stroke={th.wire} strokeWidth={1.5}>
                <line x1={P.you.x} y1={P.you.y + 32} x2={P.worker.x} y2={P.worker.y - 32} />
                <path d={path({ x: P.worker.x + 32, y: P.worker.y }, { x: P.orch.x - 36, y: P.orch.y })} />
                {SPECIALISTS.map((a) => <path key={a} d={path({ x: P.orch.x + 38, y: P.orch.y }, { x: P.spec[a].x - 52, y: P.spec[a].y })} />)}
                {SPECIALISTS.map((a) => <line key={"m" + a} x1={P.spec[a].x + 52} y1={P.spec[a].y} x2={BOX_X} y2={P.spec[a].y} />)}
                {SPECIALISTS.map((a) => <polyline key={"b" + a} points={busPts(a).map((p) => `${p.x},${p.y}`).join(" ")} strokeDasharray="3 5" strokeLinejoin="round" />)}
                <line x1={P.synth.x + 58} y1={CY} x2={P.gate.x - 38} y2={CY} />
                <line x1={P.gate.x + 38} y1={CY} x2={P.result.x - 105} y2={CY} />
                {finished && <line x1={P.gate.x + 38} y1={CY} x2={P.result.x - 105} y2={CY} stroke={th.green} strokeWidth={3.5} />}
              </g>

              {/* You */}
              <Node at={P.you} st={stateOf(tl.you, now) === "idle" ? "active" : "done"} name="You">
                <circle r={30} fill={th.surface} stroke={th.ink} strokeWidth={2} /><circle cy={-8} r={9} fill={th.ink} /><path d="M-17 17 Q0 -3 17 17 Z" fill={th.ink} />
                <Caption y={50} text="You ask" />
              </Node>

              {/* Worker */}
              <Node at={P.worker} st={stateOf(tl.worker, now)} name="Queue and background worker">
                {stateOf(tl.worker, now) === "active" && <circle r={30} fill="none" stroke={th.ink} strokeWidth={2} className="pulse-ring" />}
                <circle r={30} fill={th.surface} stroke={th.ink} strokeWidth={2} />
                <g className={stateOf(tl.worker, now) === "active" ? "gear-spin" : undefined}>
                  <circle r={10} fill="none" stroke={th.ink} strokeWidth={3.5} />
                  {[0, 45, 90, 135].map((a) => <rect key={a} x={-3} y={-17} width={6} height={34} rx={2} fill={th.ink} transform={`rotate(${a})`} />)}
                  <circle r={10} fill={th.surface} stroke={th.ink} strokeWidth={3.5} />
                </g>
                <Caption y={50} text="Worker" />
                <Caption y={63} size={10} weight={400} color={th.grey} text="runs the job" />
                {stateOf(tl.worker, now) === "done" && <Mark x={22} y={-22} status="completed" />}
              </Node>

              {/* Orchestrator */}
              <Node at={P.orch} st={agentState("orchestrator")} name="Orchestrator agent" onSelect={() => setSel("orchestrator")}>
                {agentState("orchestrator") === "active" && <polygon points="0,-42 37,-21 37,21 0,42 -37,21 -37,-21" fill="none" stroke={th.ink} strokeWidth={2} className="pulse-ring" />}
                <polygon className="focus" points="0,-36 31,-18 31,18 0,36 -31,18 -31,-18" fill={th.ink} stroke={th.ink} strokeWidth={2} />
                <g stroke={th.onInk} strokeWidth={2} fill={th.onInk}><line x1={0} y1={-10} x2={-12} y2={10} /><line x1={0} y1={-10} x2={12} y2={10} /><circle cx={0} cy={-11} r={4.5} /><circle cx={-12} cy={11} r={4} /><circle cx={12} cy={11} r={4} /></g>
                <Caption y={56} text="Orchestrator" />
                <Caption y={69} size={10} weight={400} color={th.grey} text="plans the work" />
                {agentState("orchestrator") === "done" && tl.run.orchestrator && <><Mark x={26} y={-30} status={tl.run.orchestrator.r.status} /><Caption y={82} size={10} weight={400} color={th.grey} text={`${d.plan?.tasks.length ?? "?"} tasks planned`} /></>}
              </Node>

              {/* Specialist agents, each with its own MCP server */}
              {SPECIALISTS.map((a) => {
                const ag = tl.run[a], st = agentState(a), c = th.agent[a], chips = tl.chips[a], hid = tl.hidden[a];
                const n = chips.length, top = boxTop(a, n, hid), h = boxH(n, hid);
                const srv = chips[0]?.tool.server ?? SERVER[a].name;
                const boxState: St = chips.some((x) => stateOf(x.iv, now) === "active") ? "active" : chips.length && chips.every((x) => stateOf(x.iv, now) === "done") ? "done" : chips.some((x) => stateOf(x.iv, now) !== "idle") ? "active" : "idle";
                return (
                  <g key={a}>
                    <Node at={P.spec[a]} st={st} name={`${NAME[a]} agent`} onSelect={ag ? () => setSel(a) : undefined} dim={!ag}>
                      {st === "active" && <rect x={-56} y={-34} width={112} height={68} rx={16} fill="none" stroke={c} strokeWidth={2} className="pulse-ring" />}
                      <line x1={0} y1={-28} x2={0} y2={-38} stroke={c} strokeWidth={2.5} /><circle cy={-40} r={4} fill={c} className={st === "active" ? "bob" : undefined} />
                      <rect className="focus" x={-50} y={-28} width={100} height={56} rx={14} fill={th.surface} stroke={c} strokeWidth={2.5} strokeDasharray={ag ? undefined : "5 4"} />
                      <g className={st === "active" ? "eyes-scan" : undefined}><circle cx={-14} cy={-6} r={5.5} fill={c} /><circle cx={14} cy={-6} r={5.5} fill={c} /></g>
                      <path d={st === "done" && ag?.r.status === "failed" ? "M-9 15 Q0 9 9 15" : "M-9 12 Q0 19 9 12"} fill="none" stroke={c} strokeWidth={2.5} strokeLinecap="round" />
                      <text x={0} y={46} textAnchor="middle" fontSize={11.5} fontWeight={700} fill={c}>{NAME[a]}</text>
                      <text x={0} y={59} textAnchor="middle" fontSize={10} fill={th.grey}>{st === "done" && ag ? `${ag.r.status}${ag.r.confidence !== null ? ` · ${pct(ag.r.confidence)}` : ""}` : ag ? "agent" : now > tl.resultAt - 1 ? "did not run" : "agent"}</text>
                      {st === "done" && ag && <Mark x={46} y={-26} status={ag.r.status} />}
                    </Node>

                    {/* the MCP server this agent talks to, holding its tools */}
                    <g opacity={boxState === "idle" ? 0.45 : 1} style={{ transition: "opacity 200ms" }} role="button" tabIndex={0} aria-label={`${srv} MCP server`} className="cursor-pointer outline-none"
                      onClick={() => setSel("mcp:" + a)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSel("mcp:" + a); } }}>
                      {boxState === "active" && <rect x={BOX_X - 4} y={top - 4} width={BOX_W + 8} height={h + 8} rx={10} fill="none" stroke={c} strokeWidth={2} className="pulse-ring" />}
                      <rect x={BOX_X} y={top} width={BOX_W} height={h} rx={9} fill={th.surface} stroke={c} strokeWidth={boxState === "active" ? 2.5 : 1.8} />
                      <path d={`M${BOX_X} ${top + 26} V${top + 9} Q${BOX_X} ${top} ${BOX_X + 9} ${top} H${BOX_X + BOX_W - 9} Q${BOX_X + BOX_W} ${top} ${BOX_X + BOX_W} ${top + 9} V${top + 26} Z`} fill={th.head} />
                      <text x={BOX_X + 10} y={top + 17} fontSize={10.5} fontWeight={700} fill={th.headText} fontFamily="var(--font-mono)">MCP · {clip(srv, 20)}</text>
                      {boxState === "done" && <text x={BOX_X + BOX_W - 9} y={top + 17} textAnchor="end" fontSize={11} fontWeight={700} fill={th.okText}>✓</text>}
                      {chips.map((ch) => {
                        const cs = stateOf(ch.iv, now), bad = ch.tool.status !== "succeeded", col = bad && cs === "done" ? th.red : c;
                        const write = ch.tool.permission !== "read" && ch.tool.permission !== "analyze";
                        return (
                          <g key={ch.tool.id} transform={`translate(${CHIP_X},${ch.pos.y - 10})`} opacity={cs === "idle" ? 0.4 : 1} style={{ transition: "opacity 150ms" }} role="button" tabIndex={0} aria-label={`Tool ${ch.tool.tool_name} on ${ch.tool.server}, ${ch.tool.status}`}
                            className="cursor-pointer outline-none" onClick={(e) => { e.stopPropagation(); setSel("tool:" + ch.tool.id); }} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); setSel("tool:" + ch.tool.id); } }}>
                            <rect width={CHIP_W} height={20} rx={10} fill={cs === "done" ? (bad ? th.redSoft : th.surface) : cs === "active" ? c : th.surface} stroke={col} strokeWidth={cs === "active" ? 2 : 1.3} />
                            <circle cx={10} cy={10} r={4} fill={cs === "active" ? th.onColor : write ? th.amber : col} />
                            <text x={20} y={14} fontSize={10} fill={cs === "active" ? th.onColor : th.ink} fontFamily="var(--font-mono)">{clip(ch.tool.tool_name, 21)}</text>
                            {cs === "done" && <text x={CHIP_W - 10} y={14.5} textAnchor="end" fontSize={11} fontWeight={700} fill={bad ? th.red : th.green}>{bad ? "✕" : "✓"}</text>}
                          </g>
                        );
                      })}
                      {chips.length === 0 && <text x={BOX_X + 12} y={top + 46} fontSize={10} fill={th.grey}>{tl === IDLE_TL ? "waits for a question" : frozen ? "no calls yet" : "no calls made"}</text>}
                      {hid > 0 && <text x={CHIP_X + 4} y={top + h - 8} fontSize={10} fill={th.grey}>+{hid} more tool calls</text>}
                    </g>
                  </g>
                );
              })}

              {/* Synthesis */}
              <Node at={P.synth} st={stateOf(tl.synth, now)} name="Opportunity synthesis agent" onSelect={tl.run.opportunity_experiment ? () => setSel("opportunity_experiment") : undefined}>
                {stateOf(tl.synth, now) === "active" && <rect x={-64} y={-38} width={128} height={76} rx={14} fill="none" stroke={th.ink} strokeWidth={2} className="pulse-ring" />}
                <rect className="focus" x={-56} y={-32} width={112} height={64} rx={14} fill={th.surface} stroke={th.ink} strokeWidth={2.2} />
                {[-16, -4, 8].map((y, i) => <rect key={y} x={-30 + i * 4} y={y} width={52 - i * 4} height={8} rx={3} fill={i === 0 ? th.signal : th.track} />)}
                <Caption y={52} text="Opportunity synthesis" />
                <Caption y={65} size={10} weight={400} color={th.grey} text="agent + scoring code" />
                {stateOf(tl.synth, now) === "done" && tl.run.opportunity_experiment && <Mark x={50} y={-28} status={tl.run.opportunity_experiment.r.status} />}
              </Node>

              {/* Gate */}
              <Node at={P.gate} st={stateOf(tl.gate, now)} name="Evidence and policy gate" onSelect={tl.run.policy_gate ? () => setSel("policy_gate") : undefined}>
                {stateOf(tl.gate, now) === "active" && <polygon points="-14,-40 14,-40 40,-14 40,14 14,40 -14,40 -40,14 -40,-14" fill="none" stroke={th.green} strokeWidth={2} className="pulse-ring" />}
                <polygon className="focus" points="-12,-36 12,-36 36,-12 36,12 12,36 -12,36 -36,12 -36,-12" fill={th.surface} stroke={stateOf(tl.gate, now) === "done" && d.gate && !d.gate.passed ? th.red : th.green} strokeWidth={2.5} />
                <path d="M-12 1 L-3 10 L13 -9" fill="none" stroke={stateOf(tl.gate, now) === "done" ? (d.gate?.passed === false ? th.red : th.green) : th.rule} strokeWidth={5} strokeLinecap="round" strokeLinejoin="round" />
                <Caption y={56} text="Evidence & policy gate" />
                <Caption y={69} size={10} weight={400} color={th.grey} text="independent code" />
                {stateOf(tl.gate, now) === "done" && d.gate && <Caption y={82} size={10} weight={600} color={d.gate.passed ? th.green : th.red} text={`${d.gate.checks.filter((c) => c.passed).length}/${d.gate.checks.length} checks passed`} />}
              </Node>

              {/* Result: the point of the whole run, so it gets the most room and the strongest treatment */}
              <Node at={P.result} st={finished ? "done" : "idle"} name="The outcome">
                {finished && <rect x={-113} y={-158} width={226} height={cardBottom + 158 + 8} rx={20} fill="none" stroke={th.green} strokeWidth={3} className="pulse-ring" />}
                <rect x={-105} y={-150} width={210} height={cardBottom + 150} rx={14} fill={th.surface} stroke={th.green} strokeWidth={3.5} />
                <path d="M-105 -122 V-136 Q-105 -150 -91 -150 H91 Q105 -150 105 -136 V-122 Z" fill={th.green} />
                <text x={-93} y={-130} fontSize={13} fontWeight={700} fill={th.onColor}>The outcome</text>
                {!finished && <text x={0} y={4} textAnchor="middle" fontSize={11} fill={th.grey}>Appears when the checks pass</text>}
                {finished && d.claim_assessment && (() => {
                  const ca = d.claim_assessment, col = ca.verdict === "supported" ? th.green : ca.verdict === "partially_supported" ? th.amber : ca.verdict === "not_supported" ? th.red : th.grey;
                  const holds = ca.checks.filter((c) => c.passed === true).length, fails = ca.checks.filter((c) => c.passed === false).length;
                  const words = ca.claim.split(" "), lines: string[] = [""];
                  for (const w of words) { if ((lines[lines.length - 1] + " " + w).trim().length > 30 && lines.length < 3) lines.push(w); else lines[lines.length - 1] = (lines[lines.length - 1] + " " + w).trim(); }
                  return (
                    <g>
                      <text x={-93} y={-100} fontSize={10.5} fill={th.grey}>Claim checked</text>
                      {lines.map((l, i) => <text key={i} x={-93} y={-84 + i * 13} fontSize={11} fontStyle="italic" fill={th.ink}>{i === 0 ? "“" : ""}{clip(l, 30)}{i === lines.length - 1 ? "”" : ""}</text>)}
                      <rect x={-93} y={-30} width={186} height={44} rx={10} fill={col} opacity={th.dark ? 0.2 : 0.12} />
                      <text x={0} y={-3} textAnchor="middle" fontSize={17} fontWeight={700} fill={col}>{clip(label(ca.verdict), 20)}</text>
                      <text x={0} y={30} textAnchor="middle" fontSize={11} fill={th.ink}>{holds} checks hold · {fails} fail</text>
                    </g>
                  );
                })()}
                {finished && !d.claim_assessment && (
                  <g>
                    <text x={-93} y={-102} fontSize={11.5} fontWeight={700} fill={th.ink}>{d.opportunities.length} ranked {d.opportunities.length === 1 ? "opportunity" : "opportunities"}</text>
                    {[...d.opportunities].sort((a, b) => b.score - a.score).slice(0, 3).map((o, i) => {
                      const [l1, l2] = wrap2(o.title, 26), y = -84 + i * 58;
                      return (
                        <g key={o.id} transform={`translate(0,${y})`}>
                          <circle cx={-82} cy={6} r={8} fill={i === 0 ? th.green : th.track} /><text x={-82} y={10} textAnchor="middle" fontSize={10} fontWeight={700} fill={i === 0 ? th.onColor : th.ink}>{i + 1}</text>
                          <text x={-68} y={6} fontSize={11} fontWeight={700} fill={th.ink}>{l1}</text>
                          <text x={-68} y={19} fontSize={11} fontWeight={700} fill={th.ink}>{l2}</text>
                          <rect x={-68} y={26} width={70} height={5} rx={2.5} fill={th.track} /><rect x={-68} y={26} width={Math.max(2, o.score * 0.7)} height={5} rx={2.5} fill={i === 0 ? th.green : th.signal} />
                          <text x={8} y={32} fontSize={10.5} fontWeight={700} fill={th.ink}>{o.score.toFixed(0)}</text>
                          <text x={26} y={32} fontSize={10} fill={th.grey}>{o.scope.unique_customers} customers</text>
                        </g>
                      );
                    })}
                  </g>
                )}
                {finished && d.gate && (
                  <g><line x1={-93} x2={93} y1={yG} y2={yG} stroke={th.rule} />
                    <text x={-93} y={yG + 16} fontSize={10.5} fill={d.gate.passed ? th.green : th.red} fontWeight={600}>{d.gate.passed ? "✓" : "✕"} {d.gate.checks.filter((c) => c.passed).length}/{d.gate.checks.length} checks passed</text></g>
                )}
                {finished && <g><rect x={-93} y={yG + 26} width={186} height={22} rx={11} fill={th.amberSoft} stroke={th.amber} strokeWidth={1.2} /><text x={0} y={yG + 41} textAnchor="middle" fontSize={11} fontWeight={700} fill={th.amber}>Waiting for your decision</text></g>}
                <text y={cardBottom + 26} textAnchor="middle" fontSize={10} fill={th.grey}>Any write to another system needs</text>
                <text y={cardBottom + 38} textAnchor="middle" fontSize={10} fill={th.grey}>your approval first, then goes</text>
                <text y={cardBottom + 50} textAnchor="middle" fontSize={10} fill={th.grey}>through the engineering MCP server.</text>
              </Node>

              {/* flowing tokens */}
              {tl.tokens.map((k, i) => {
                const p = (now - k.t0) / k.dur;
                if (p <= 0 || p >= 1) return null;
                const e = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
                const q = k.pts ? polyAt(k.pts, e) : cubic(k.a, k.b, e), col = tokColor(k.color);
                return <g key={i}><circle cx={q.x} cy={q.y} r={9} fill={col} opacity={th.dark ? 0.28 : 0.18} /><circle cx={q.x} cy={q.y} r={5} fill={col} stroke={th.halo} strokeWidth={1.5} /></g>;
              })}
            </svg>
          </div>

          {/* stage variant: one caption line and a few small controls instead of the full panels */}
          {stage && !frozen && (
            <div className="flex flex-wrap items-center justify-between gap-2 px-1" aria-live="polite">
              <p className="min-w-0 flex-1 truncate text-[13px]" style={{ color: th.grey }}>
                {finished ? "Done. Nothing was written anywhere. Any change needs your approval first." : visible.length ? visible[visible.length - 1].text : "Starting…"}
              </p>
              <div className="flex items-center gap-1">
                <button type="button" className={pillBtn} style={{ color: th.grey }} aria-label={playing ? "Pause" : now >= tl.T ? "Play again" : "Play"} title={playing ? "Pause" : now >= tl.T ? "Play again" : "Play"} onClick={toggle}><Icon>{playing ? I.pause : I.play}</Icon></button>
                <button type="button" className={pillBtn} style={{ color: th.grey }} aria-label="Restart the replay" title="Restart the replay" onClick={() => { setNow(0); setPlaying(true); }}><Icon>{I.restart}</Icon></button>
                <button type="button" className={pillBtn} style={{ color: th.grey }} aria-label="Skip to result" title="Skip to result" onClick={() => { setPlaying(false); setNow(tl.T); }}><Icon>{I.skip}</Icon></button>
                {finished && d.id && <Link href={`/agents/${d.id}`} className="ml-1 rounded-full px-3 py-1.5 text-xs font-medium" style={{ background: th.pill, border: `1px solid ${th.pillBorder}`, color: th.ink }}>Open full results</Link>}
              </div>
            </div>
          )}

          {/* controls: one rounded bar, like a chat input */}
          <div className={cx("flex flex-wrap items-center gap-1.5 rounded-[28px] px-2.5 py-2 sm:flex-nowrap sm:rounded-full", full && "sticky bottom-3 z-10 shadow-[0_8px_30px_rgba(0,0,0,0.45)]", stage && "hidden!")} style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }}>
            <button type="button" className={pillBtn} style={{ color: th.grey }} aria-label="Restart" title="Restart" onClick={() => { setNow(0); setPlaying(true); }}><Icon>{I.restart}</Icon></button>
            <button type="button" className={pillBtn} style={{ color: th.grey }} aria-label="Skip to result" title="Skip to result" onClick={() => { setPlaying(false); setNow(tl.T); }}><Icon>{I.skip}</Icon></button>
            <input type="range" min={0} max={tl.T} step={tl.T / 600} value={now} onChange={(e) => { setPlaying(false); setNow(Number(e.target.value)); }} aria-label="Replay position"
              className="order-last mx-1 h-6 w-full min-w-40 sm:order-none sm:w-auto sm:flex-1" style={{ accentColor: th.accent }} />
            <span className="num w-[5.5rem] shrink-0 text-center text-xs" style={{ color: th.grey }}>{fmt(replaySec)} / {fmt(totalSec)}</span>
            <select value={speed} onChange={(e) => setSpeed(Number(e.target.value))} aria-label="Replay speed" className="h-8 shrink-0 cursor-pointer rounded-full px-2 text-xs" style={{ background: "transparent", color: th.ink, border: `1px solid ${th.pillBorder}` }}>
              <option value={0.5}>0.5×</option><option value={1}>1×</option><option value={2}>2×</option><option value={4}>4×</option>
            </select>
            <button type="button" onClick={toggle} aria-label={playing ? "Pause" : now >= tl.T ? "Play again" : "Play"} title={playing ? "Pause" : now >= tl.T ? "Play again" : "Play"}
              className="ml-1 grid size-10 shrink-0 place-items-center rounded-full text-white transition-transform hover:scale-105" style={{ background: th.accent }}>
              <Icon size={22}>{playing ? I.pause : I.play}</Icon>
            </button>
          </div>

          {/* what each thing is */}
          <section className={cx("rounded-2xl border border-rule bg-surface px-5 py-4", stage && "hidden!")} aria-label="How to read this picture">
            <h3 className="mb-3 text-[13px] font-semibold">How to read this picture</h3>
            <dl className="grid gap-x-6 gap-y-4 text-[13px] sm:grid-cols-2 lg:grid-cols-3">
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><rect x="5" y="4" width="30" height="20" rx="6" fill={th.surface} stroke={th.agent.customer_voice} strokeWidth="2.5" /><circle cx="15" cy="12" r="2.5" fill={th.agent.customer_voice} /><circle cx="25" cy="12" r="2.5" fill={th.agent.customer_voice} /></svg>} term="Agent (multi-agent system)">A robot. An AI worker with one job and a fixed list of tools it may use. Four specialists, each in its own colour, run at the same time. The hexagon plans, the agent in the green zone writes up opportunities.</Legend>
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><rect x="3" y="2" width="34" height="24" rx="4" fill={th.surface} stroke={th.agent.customer_voice} strokeWidth="2" /><path d="M3 6a4 4 0 0 1 4-4h26a4 4 0 0 1 4 4v6H3z" fill={th.head} /></svg>} term="MCP server">The box with the solid header. A small service that exposes data as named tools, using the Model Context Protocol. Agents can't touch the database directly. They can only call tools on these four servers.</Legend>
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><rect x="3" y="7" width="34" height="14" rx="7" fill={th.surface} stroke={th.agent.customer_voice} strokeWidth="1.8" /><circle cx="11" cy="14" r="3" fill={th.agent.customer_voice} /></svg>} term="Tool call">The pill inside a server. One question asked of the data, such as <span className="num">search_feedback</span>. ✓ means it worked, ✕ means it failed. An amber dot would mark a tool that can write.</Legend>
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><polygon points="20,1 34,8 34,20 20,27 6,20 6,8" fill={th.ink} /></svg>} term="Orchestrator">The hexagon. It reads your question, decides which specialists are needed and hands out the tasks.</Legend>
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><polygon points="13,2 27,2 38,11 38,17 27,26 13,26 2,17 2,11" fill={th.surface} stroke={th.green} strokeWidth="2.5" /><path d="M13 14l5 5 10-10" fill="none" stroke={th.green} strokeWidth="3" /></svg>} term="Gate">An independent checker, plain code, not an agent. It verifies every citation is real and that nothing was written anywhere before the result is shown.</Legend>
              <Legend icon={<svg viewBox="0 0 40 28" className="h-7 w-10"><circle cx="20" cy="14" r="9" fill={th.agent.customer_voice} opacity="0.25" /><circle cx="20" cy="14" r="5" fill={th.agent.customer_voice} stroke={th.halo} strokeWidth="1.5" /></svg>} term="Moving dot">A request or its evidence travelling between parts. Its colour tells you which specialist sent it.</Legend>
            </dl>
          </section>

          <div className={cx("grid gap-4 lg:grid-cols-2", stage && "hidden!")}>
            <section className="rounded-2xl border border-rule bg-surface">
              <h3 className="border-b border-rule-2 px-5 py-3 text-[13px] font-semibold">What is happening</h3>
              <ol className="max-h-72 overflow-y-auto" aria-live="off">
                {visible.length === 0 && <li className="px-5 py-3 text-[13px] text-ink-3">Press play.</li>}
                {[...visible].reverse().map((e, i) => (
                  <li key={e.t + e.text} className={cx("border-b border-rule-2 px-5 py-2 text-[13px] last:border-0", i === 0 && "bg-signal-soft/40")}>
                    <span className="mr-2 inline-block size-2 rounded-full align-middle" style={{ background: e.who && e.who in th.agent ? th.agent[e.who as Spec] : e.tone === "bad" ? th.red : e.tone === "warn" ? th.amber : e.tone === "ok" ? th.green : th.ink }} />
                    <span className={e.tone === "bad" ? "text-alarm" : undefined}>{e.text}</span>
                  </li>
                ))}
              </ol>
            </section>
            <section className="rounded-2xl border border-rule bg-surface">
              <h3 className="border-b border-rule-2 px-5 py-3 text-[13px] font-semibold">{selRun ? NAME[sel as string] : selChip ? `${selChip.tool.server}.${selChip.tool.tool_name}` : selMcp ? `MCP server: ${tl.chips[selMcp][0]?.tool.server ?? SERVER[selMcp].name}` : "Details"}</h3>
              <div className="px-5 py-3 text-[13px]">
                {!selRun && !selChip && !selMcp && <p className="text-ink-3">Select an agent, an MCP server or a tool call to see what it did.</p>}
                {selMcp && (
                  <div className="flex flex-col gap-2">
                    <p>This is the <b>{tl.chips[selMcp][0]?.tool.server ?? SERVER[selMcp].name}</b> MCP server. It exposes {SERVER[selMcp].blurb} as tools. {NAME[selMcp]} can call only the tools it is allowed to, and each call carries a short-lived token limited to your organization and to read or analyze access.</p>
                    <ul className="flex flex-col gap-1">{tl.chips[selMcp].map((c) => <li key={c.tool.id} className="flex items-center gap-2 text-xs"><Status value={c.tool.status} /><span className="num">{c.tool.tool_name}</span><span className="text-ink-3">{dur(c.tool.duration_ms)}</span></li>)}</ul>
                    {tl.chips[selMcp].length === 0 && <p className="text-xs text-ink-3">No calls were made to this server in this run.</p>}
                  </div>
                )}
                {selRun && (
                  <div className="flex flex-col gap-2">
                    <div className="flex items-center gap-2"><Status value={selRun.r.status} /><span className="num text-xs text-ink-3">{dur(selRun.r.duration_ms)} · {selRun.r.tool_calls} tool calls{selRun.r.confidence !== null ? ` · ${pct(selRun.r.confidence)} confidence` : ""}</span></div>
                    <p>{selRun.r.summary || "No summary recorded."}</p>
                    {selRun.r.limitations.length > 0 && <ul className="list-disc pl-5 text-xs text-caution">{selRun.r.limitations.map((l, i) => <li key={i}>{l}</li>)}</ul>}
                    {sel === "policy_gate" && d.gate && <ul className="flex flex-col gap-1">{d.gate.checks.map((c) => <li key={c.name} className="text-xs"><Badge tone={c.passed ? "verified" : "alarm"}>{c.passed ? "pass" : "fail"}</Badge> <b>{label(c.name)}.</b> {c.detail}</li>)}</ul>}
                    {sel !== "policy_gate" && d.findings.filter((f) => f.agent_name === sel).map((f) => <p key={f.id} className="text-xs text-ink-2"><b>{f.title}.</b> {f.summary}</p>)}
                  </div>
                )}
                {selChip && (
                  <div className="flex flex-col gap-1.5">
                    <p className="text-xs text-ink-3">A tool on the {selChip.tool.server} MCP server, called by the {NAME[selChip.tool.agent_name ?? ""] ?? "an"} agent.</p>
                    <div className="flex items-center gap-2"><Status value={selChip.tool.status} /><Badge>{selChip.tool.permission.replace("_", " ")}</Badge><span className="num text-xs text-ink-3">{dur(selChip.tool.duration_ms)}</span></div>
                    <p className="text-ink-2">{selChip.tool.permission === "read" || selChip.tool.permission === "analyze" ? "Read-only: it can't change anything." : "A write tool. It needs a human approval."}</p>
                    {selChip.tool.error && <p className="text-alarm">{selChip.tool.error}</p>}
                  </div>
                )}
              </div>
            </section>
          </div>

          {!stage && finished && top && (
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-verified/30 bg-verified-soft px-5 py-3 text-[13px]">
              <span>The replay ends where you come in. Nothing leaves the system until you decide, then review the plan, then approve each external write.</span>
              <Link href={`/opportunities/${top.id}`} className="font-medium text-signal underline">Open the top opportunity</Link>
            </div>
          )}
        </div>
      </div>
    </ThemeCtx.Provider>
  );
}

function Legend({ icon, term, children }: { icon: ReactNode; term: string; children: ReactNode }) {
  return (
    <div className="flex gap-3"><span className="shrink-0 pt-0.5" aria-hidden>{icon}</span><div><dt className="font-semibold">{term}</dt><dd className="text-ink-2">{children}</dd></div></div>
  );
}

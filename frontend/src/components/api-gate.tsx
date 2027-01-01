"use client";
import { useEffect, useState, type ReactNode } from "react";
import { API_BASE } from "@/lib/api";
import { Button } from "./ui";

/**
 * Free hosting puts the API to sleep when nobody is using it, and waking it takes up to a minute.
 * This gate pings the API when the app opens, tells the visitor what is happening while it wakes,
 * and only shows the app (login included) once the server answers. Nothing else calls the API
 * until then, so visitors never see "Can't reach the ProductOS API" during a normal wake-up.
 */

const AWAKE_KEY = "productos.awake";
const AWAKE_TTL = 10 * 60_000; // the free API sleeps after about 15 minutes idle
const SHOW_AFTER_MS = 800; // stay blank for a fast response, so an awake server shows no flash
const GIVE_UP_MS = 3 * 60_000;
const TYPICAL_WAKE_S = 60;

let awakeAt = 0;

function recentlyAwake(): boolean {
  if (Date.now() - awakeAt < AWAKE_TTL) return true;
  try {
    const t = Number(window.sessionStorage.getItem(AWAKE_KEY));
    if (t && Date.now() - t < AWAKE_TTL) { awakeAt = t; return true; }
  } catch { /* storage unavailable */ }
  return false;
}
function markAwake() {
  awakeAt = Date.now();
  try { window.sessionStorage.setItem(AWAKE_KEY, String(awakeAt)); } catch { /* storage unavailable */ }
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

async function probe(path: string, timeoutMs: number): Promise<boolean> {
  const ctl = new AbortController();
  const t = setTimeout(() => ctl.abort(), timeoutMs);
  try {
    const res = await fetch(API_BASE + path, { cache: "no-store", signal: ctl.signal });
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(t);
  }
}

type Phase = "checking" | "waiting" | "ready" | "failed";
type Step = "server" | "database";

export function ApiGate({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>("checking");
  const [step, setStep] = useState<Step>("server");
  const [elapsed, setElapsed] = useState(0);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (recentlyAwake()) { setPhase("ready"); return; }
    let cancelled = false;
    const started = Date.now();
    setPhase("checking"); setStep("server"); setElapsed(0);
    const show = setTimeout(() => setPhase((p) => (p === "checking" ? "waiting" : p)), SHOW_AFTER_MS);
    const tick = setInterval(() => setElapsed(Math.floor((Date.now() - started) / 1000)), 1000);

    (async () => {
      // 1. Wait for the API process to answer. A sleeping Render service returns 502 or hangs until it is up.
      while (!cancelled && !(await probe("/health", 8000))) {
        if (Date.now() - started > GIVE_UP_MS) { if (!cancelled) setPhase("failed"); return; }
        await sleep(2000);
      }
      if (cancelled) return;
      // 2. Wake the database too. Carry on after about 16 seconds either way; the app handles real errors itself.
      setStep("database");
      for (let i = 0; i < 8 && !cancelled; i++) {
        if (await probe("/health/ready", 8000)) break;
        await sleep(2000);
      }
      if (cancelled) return;
      markAwake();
      setPhase("ready");
    })();

    return () => { cancelled = true; clearTimeout(show); clearInterval(tick); };
  }, [attempt]);

  if (phase === "ready") return <>{children}</>;
  if (phase === "checking") return <div className="min-h-screen" aria-hidden />;

  const failed = phase === "failed";
  const pct = failed ? 100 : step === "database" ? 92 : Math.min(85, 8 + (elapsed / TYPICAL_WAKE_S) * 77);
  let host = API_BASE;
  try { host = new URL(API_BASE).host; } catch { /* keep raw value */ }

  return (
    <main className="flex min-h-screen items-center justify-center px-6 py-12">
      <div className="w-full max-w-md" role="status" aria-live="polite">
        <div className="display text-2xl">ProductOS</div>

        {failed ? (
          <>
            <h1 className="display mt-8 text-[28px] leading-tight">The server isn&apos;t answering</h1>
            <p className="mt-3 text-[14px] text-ink-2">
              It has been over three minutes. The free host may be down or restarting. Try again in a minute.
            </p>
            <div className="mt-6"><Button variant="primary" onClick={() => setAttempt((n) => n + 1)}>Try again</Button></div>
            <p className="num mt-8 break-all text-xs text-ink-3">Checked {host}</p>
          </>
        ) : (
          <>
            <h1 className="display mt-8 text-[28px] leading-tight">Waking up the server</h1>
            <p className="mt-3 text-[14px] text-ink-2">
              This demo runs on free hosting, which sleeps when nobody is using it. Starting it again takes up to a minute. The sign-in page opens as soon as it is ready.
            </p>

            <div className="mt-7 h-1.5 overflow-hidden rounded-full bg-rule-2">
              <div className="h-full rounded-full bg-signal transition-[width] duration-1000 ease-out" style={{ width: `${pct}%` }} />
            </div>

            <ol className="mt-6 flex flex-col gap-3 text-[14px]">
              <GateStep state={step === "server" ? "active" : "done"} label="Starting the API server" />
              <GateStep state={step === "database" ? "active" : "todo"} label="Connecting to the database" />
              <GateStep state="todo" label="Opening the app" />
            </ol>

            <p className="num mt-8 text-xs text-ink-3">{elapsed}s · {host}</p>
          </>
        )}
      </div>
    </main>
  );
}

function GateStep({ state, label }: { state: "todo" | "active" | "done"; label: string }) {
  return (
    <li className={state === "todo" ? "flex items-center gap-3 text-ink-3" : "flex items-center gap-3 text-ink"}>
      <span className="flex size-4 items-center justify-center" aria-hidden>
        {state === "done" && (
          <svg viewBox="0 0 16 16" className="size-4 text-verified" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M3 8.5l3.2 3.2L13 4.8" /></svg>
        )}
        {state === "active" && <span className="live-dot size-2.5 rounded-full bg-signal" />}
        {state === "todo" && <span className="size-2 rounded-full bg-rule" />}
      </span>
      {label}
    </li>
  );
}

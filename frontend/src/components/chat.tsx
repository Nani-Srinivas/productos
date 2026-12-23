"use client";
import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { get, post } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { InvestigationDetail, InvestigationSummary } from "@/lib/types";
import { useFail } from "./ui";
import { blankDetail, DARK, I, Icon, IDLE_TL, LIGHT, liveTimeline, Replay, THEME_KEY, themeStyle } from "./replay";

const EXAMPLES = [
  "Why are new users abandoning onboarding?",
  "70% of customers asked for a mobile app. Is that true?",
  "Which dashboard problems affect our enterprise customers most?",
];

type Phase = "idle" | "waiting" | "done" | "error";

/**
 * New chat: the replay picture on its own, switched off until you ask something.
 * Asking starts a real investigation. While it runs, the picture follows what the server has recorded so far
 * (queue, orchestrator, agents, tool calls). When it finishes, the whole run plays out from the start.
 */
export function ChatScreen() {
  const { workspaceId, can } = useAuth();
  const qc = useQueryClient();
  const router = useRouter();
  const fail = useFail();
  const [dark, setDark] = useState(true);
  const [q, setQ] = useState("");
  const [asked, setAsked] = useState("");
  const [id, setId] = useState<string | null>(null);
  const [secs, setSecs] = useState(0);
  const [showEx, setShowEx] = useState(true);
  const th = dark ? DARK : LIGHT;

  useEffect(() => { try { if (localStorage.getItem(THEME_KEY) === "light") setDark(false); } catch { /* storage unavailable: keep the default */ } }, []);
  const pick = (v: boolean) => { setDark(v); try { localStorage.setItem(THEME_KEY, v ? "dark" : "light"); } catch { /* not persisted */ } };

  const start = useMutation({
    mutationFn: (question: string) => post<InvestigationSummary>("/investigations", { workspace_id: workspaceId, question }),
    onSuccess: (r) => { setId(r.id); qc.invalidateQueries({ queryKey: ["investigations"] }); },
    onError: (e, question) => { setAsked(""); setQ(question); fail(e); },
  });
  const inv = useQuery({
    queryKey: ["chat-investigation", id],
    queryFn: () => get<InvestigationDetail>(`/investigations/${id}`),
    enabled: !!id,
    refetchInterval: (query) => {
      if (query.state.status === "error") return false;
      const s = query.state.data?.status;
      return !s || s === "queued" || s === "running" ? 800 : false;
    },
  });

  const d = inv.data;
  const running = !d || d.status === "queued" || d.status === "running";
  const phase: Phase = !asked ? "idle" : inv.isError ? "error" : !id || running ? "waiting" : "done";
  const busy = phase === "waiting";

  useEffect(() => {
    if (phase !== "waiting") return;
    setSecs(0);
    const t = setInterval(() => setSecs((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, [phase]);

  const blank = useMemo(() => blankDetail(), []);
  const live = useMemo(() => liveTimeline(d ?? null, d?.status === "running" ? "running" : "queued"), [d]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const text = q.trim();
    if (text.length < 5 || busy || start.isPending) return;
    setAsked(text); setId(null); setQ("");
    start.mutate(text);
  };

  const canAsk = can("analyst");
  const bubble = <svg viewBox="0 0 20 20" width={18} height={18} aria-hidden><path d="M4 5.5h12v8H9.5L6 16.5v-3H4z" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" /></svg>;

  const idle = phase === "idle";

  const box = canAsk ? (
    <form onSubmit={submit} className="mx-auto w-full max-w-[760px]">
      <div className="flex items-center gap-1 rounded-full py-1.5 pl-2 pr-2 focus-within:outline focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-signal"
        style={{ background: th.pill, border: `1px solid ${th.pillBorder}`, boxShadow: th.dark ? "0 12px 40px rgba(0,0,0,0.6)" : "0 12px 40px rgba(22,32,43,0.14)" }}>
        <button type="button" onClick={() => setShowEx((v) => !v)} aria-pressed={showEx} aria-label="Show example questions" title="Example questions"
          className="grid size-10 shrink-0 place-items-center rounded-full transition-colors hover:bg-(--hov)" style={{ color: th.grey }}>
          <Icon size={22}><path d="M10 4v12M4 10h12" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /></Icon>
        </button>
        <input value={q} onChange={(e) => setQ(e.target.value)} maxLength={1000} disabled={busy} aria-label="Question" autoComplete="off"
          placeholder={busy ? "Working on your question…" : "Ask a product question, or paste a claim to check"}
          className="min-w-0 flex-1 bg-transparent py-2 pl-1 text-[16px] outline-none placeholder:text-ink-3" style={{ color: th.ink }} />
        <button type="submit" disabled={busy || start.isPending || q.trim().length < 5} aria-label="Send" title="Send"
          className="grid size-10 shrink-0 place-items-center rounded-full text-white transition-opacity disabled:opacity-40" style={{ background: th.accent }}>
          <Icon size={20}><path d="M10 16V5M5.5 9.5 10 5l4.5 4.5" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" /></Icon>
        </button>
      </div>
      {idle && showEx && (
        <ul className="mt-4 flex flex-col px-3">
          {EXAMPLES.map((x) => (
            <li key={x}>
              <button type="button" onClick={() => setQ(x)} className="flex w-full items-center gap-4 rounded-xl px-3 py-2.5 text-left text-[15px] transition-colors hover:bg-(--hov)" style={{ color: th.ink }}>
                <span style={{ color: th.grey }}>{bubble}</span>{x}
              </button>
            </li>
          ))}
        </ul>
      )}
    </form>
  ) : (
    <p className="text-center text-[13px]" style={{ color: th.grey }}>Your role can read results but not start investigations.</p>
  );

  return (
    <div style={{ ...themeStyle(th), background: th.page }} className="relative flex h-[calc(100vh-46px)] flex-col gap-3 overflow-hidden px-4 pt-3 sm:px-6 lg:h-screen" data-chat-theme={dark ? "dark" : "light"}>
      <div className="flex items-center justify-between gap-3 px-1">
        <h1 className="text-[15px] font-semibold">New chat</h1>
        <div className="flex items-center gap-2">
          {!idle && (
            <button type="button" onClick={() => router.push(`/chat?n=${Date.now()}`)} className="flex h-8 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors hover:bg-(--hov)" style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }}>
              <Icon size={14}><path d="M10 4v12M4 10h12" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></Icon>Ask another question
            </button>
          )}
          <div role="group" aria-label="Colour theme" className="flex rounded-full p-0.5" style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }}>
            {([[true, "Dark", I.moon], [false, "Light", I.sun]] as const).map(([v, name, icon]) => (
              <button key={name} type="button" aria-pressed={dark === v} onClick={() => pick(v)} className="flex h-7 items-center gap-1.5 rounded-full px-3 text-xs font-medium transition-colors"
                style={{ background: dark === v ? th.toggleOn : "transparent", color: dark === v ? th.ink : th.grey }}><Icon size={14}>{icon}</Icon>{name}</button>
            ))}
          </div>
        </div>
      </div>

      {/* the picture takes the full width. Before a question it is cut off by the chat box; after, it fits the screen, so nothing scrolls */}
      <div className="mx-auto flex w-full max-w-[1700px] flex-col gap-3">
        {!idle && <div className="ml-auto max-w-[75%] rounded-3xl px-4 py-2 text-[14px]" style={{ background: th.pill, border: `1px solid ${th.pillBorder}` }}>{asked}</div>}

        {phase === "idle" && <Replay key="idle" d={blank} variant="stage" frozen={IDLE_TL} dark={dark} />}
        {phase === "waiting" && <Replay key="live" d={d ?? blank} variant="stage" frozen={live} dark={dark} fit />}
        {phase === "done" && d && <Replay key={d.id} d={d} variant="stage" dark={dark} fit />}

        {phase === "waiting" && (
          <p className="px-1 text-[13px]" style={{ color: th.grey }} aria-live="polite">
            {!d || d.status === "queued" ? "In the queue. A background worker picks it up next." : "The agents are working on it. Tool calls appear as they finish."}
            <span className="num ml-2">{secs}s</span>
            <span className="ml-2">The full flow plays as soon as the answer is ready.</span>
          </p>
        )}
        {phase === "done" && d?.status === "failed" && d.error && <p className="px-1 text-[13px]" style={{ color: th.red }}>The run failed: {d.error}</p>}
        {phase === "error" && (
          <p className="px-1 text-[13px]" style={{ color: th.red }}>
            Couldn&apos;t load this investigation.{" "}
            <button type="button" className="underline" onClick={() => inv.refetch()}>Try again</button>
          </p>
        )}
      </div>

      {/* only before a question: the chat box floats over the lower part of the picture, which fades out behind it */}
      {idle && (
        <div className="absolute inset-x-0 bottom-0 z-10 px-4 pb-6 pt-20 sm:px-6" style={{ background: `linear-gradient(to bottom, transparent, ${th.page} 72px)` }}>{box}</div>
      )}
    </div>
  );
}

"use client";
import { useEffect, useRef, type ButtonHTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";
import { useToast } from "./toast";
import { ApiError } from "@/lib/api";

export function cx(...a: (string | false | null | undefined)[]) { return a.filter(Boolean).join(" "); }

export function errText(e: unknown): string { return e instanceof ApiError || e instanceof Error ? e.message : "Something went wrong"; }
export function useFail() { const t = useToast(); return (e: unknown) => t(errText(e), "error"); }

/* ---------- buttons & fields ---------- */
type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & { variant?: "primary" | "secondary" | "ghost" | "danger"; small?: boolean; busy?: boolean };
export function Button({ variant = "secondary", small, busy, className, children, disabled, ...rest }: BtnProps) {
  const v = {
    primary: "bg-signal text-white hover:bg-[#2335b3] border-signal",
    secondary: "bg-surface text-ink hover:bg-paper border-rule",
    ghost: "bg-transparent text-ink-2 hover:bg-rule-2 border-transparent",
    danger: "bg-surface text-alarm hover:bg-alarm-soft border-alarm/40",
  }[variant];
  return (
    <button
      {...rest}
      disabled={disabled || busy}
      className={cx("inline-flex items-center justify-center gap-1.5 rounded-md border font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50", small ? "h-7 px-2.5 text-xs" : "h-9 px-3.5 text-[13px]", v, className)}
    >
      {busy && <span className="live-dot inline-block size-1.5 rounded-full bg-current" aria-hidden />}
      {children}
    </button>
  );
}

const fieldCls = "w-full rounded-md border border-rule bg-surface px-2.5 py-1.5 text-[13px] text-ink placeholder:text-ink-3 focus:border-signal disabled:bg-paper";
export function Input(p: InputHTMLAttributes<HTMLInputElement>) { return <input {...p} className={cx(fieldCls, "h-9", p.className)} />; }
export function Select(p: SelectHTMLAttributes<HTMLSelectElement>) { return <select {...p} className={cx(fieldCls, "h-9", p.className)} />; }
export function Textarea(p: TextareaHTMLAttributes<HTMLTextAreaElement>) { return <textarea {...p} className={cx(fieldCls, "min-h-20 leading-snug", p.className)} />; }
export function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <label className="flex flex-col gap-1">
      <span className="text-xs font-medium text-ink-2">{label}</span>
      {children}
      {hint && <span className="text-xs text-ink-3">{hint}</span>}
    </label>
  );
}

/* ---------- surfaces ---------- */
export function Panel({ title, action, children, className, flush }: { title?: ReactNode; action?: ReactNode; children: ReactNode; className?: string; flush?: boolean }) {
  return (
    <section className={cx("rounded-md border border-rule bg-surface", className)}>
      {(title || action) && (
        <header className="flex items-center justify-between gap-3 border-b border-rule-2 px-4 py-2.5">
          <h2 className="text-[13px] font-semibold text-ink">{title}</h2>
          {action}
        </header>
      )}
      <div className={flush ? "" : "p-4"}>{children}</div>
    </section>
  );
}

export function PageHeader({ title, intro, actions }: { title: string; intro?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-2xl">
        <h1 className="display text-[30px] leading-tight">{title}</h1>
        {intro && <p className="mt-1 text-[13.5px] text-ink-2">{intro}</p>}
      </div>
      {actions && <div className="flex items-center gap-2">{actions}</div>}
    </div>
  );
}

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-start gap-2 px-4 py-10 sm:items-center sm:text-center">
      <p className="text-[14px] font-semibold">{title}</p>
      {children && <p className="max-w-md text-[13px] text-ink-2">{children}</p>}
      {action}
    </div>
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return <div className="flex items-center gap-2 px-4 py-8 text-[13px] text-ink-3"><span className="live-dot size-1.5 rounded-full bg-signal" />{what}…</div>;
}
export function ErrorBox({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div className="m-4 rounded-md border border-alarm/30 bg-alarm-soft px-3 py-2.5 text-[13px] text-alarm" role="alert">
      {errText(error)} {retry && <button onClick={retry} className="ml-2 underline">Try again</button>}
    </div>
  );
}

/* ---------- badges ---------- */
type Tone = "neutral" | "signal" | "verified" | "caution" | "alarm";
const tones: Record<Tone, string> = {
  neutral: "bg-rule-2 text-ink-2",
  signal: "bg-signal-soft text-signal",
  verified: "bg-verified-soft text-verified",
  caution: "bg-caution-soft text-caution",
  alarm: "bg-alarm-soft text-alarm",
};
export function Badge({ tone = "neutral", children, className }: { tone?: Tone; children: ReactNode; className?: string }) {
  return <span className={cx("inline-flex items-center gap-1 whitespace-nowrap rounded-sm px-1.5 py-0.5 text-[11.5px] font-medium", tones[tone], className)}>{children}</span>;
}
const STATUS_TONE: Record<string, Tone> = {
  completed: "verified", succeeded: "verified", passed: "verified", executed: "verified", active: "verified", verified: "verified", accepted: "verified", approved: "verified", success: "verified", supported: "verified", ok: "verified", high: "verified",
  partial: "caution", partially_supported: "caution", pending: "caution", awaiting_review: "caution", unverified: "caution", stale: "caution", deferred: "caution", medium: "caution", inconclusive: "caution", suspicious: "caution", candidate: "signal", duplicate: "neutral",
  failed: "alarm", denied: "alarm", timeout: "alarm", rejected: "alarm", error: "alarm", flagged: "alarm", not_supported: "alarm", failure: "alarm", guardrail_breach: "alarm", source_deleted: "alarm", expired: "alarm", low: "alarm",
  accept: "verified", reject: "alarm", defer: "caution",
  running: "signal", queued: "neutral", drafting: "signal", in_experiment: "signal", insufficient_data: "neutral", skipped: "neutral", merged: "neutral", disabled: "neutral",
};
export function Status({ value }: { value: string }) {
  const tone = STATUS_TONE[value] ?? "neutral";
  return <Badge tone={tone}>{(value === "running" || value === "queued") && <span className="live-dot size-1.5 rounded-full bg-current" />}{value.replace(/_/g, " ")}</Badge>;
}

/* ---------- tabs ---------- */
export function Tabs<T extends string>({ tabs, value, onChange }: { tabs: { id: T; label: string; count?: number }[]; value: T; onChange: (t: T) => void }) {
  return (
    <div role="tablist" className="mb-5 flex gap-5 border-b border-rule">
      {tabs.map((t) => (
        <button key={t.id} role="tab" aria-selected={value === t.id} onClick={() => onChange(t.id)}
          className={cx("-mb-px border-b-2 pb-2 text-[13px] font-medium", value === t.id ? "border-signal text-ink" : "border-transparent text-ink-3 hover:text-ink")}>
          {t.label}{t.count !== undefined && <span className="num ml-1.5 text-ink-3">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

/* ---------- overlays ---------- */
function useEscape(onClose: () => void) {
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);
}

export function Modal({ title, onClose, children, footer, wide }: { title: string; onClose: () => void; children: ReactNode; footer?: ReactNode; wide?: boolean }) {
  useEscape(onClose);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { ref.current?.focus(); }, []);
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-ink/40 p-4 pt-[8vh]" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-label={title} className={cx("w-full rounded-md bg-surface shadow-xl outline-none", wide ? "max-w-3xl" : "max-w-lg")}>
        <header className="flex items-center justify-between border-b border-rule-2 px-5 py-3">
          <h2 className="text-[15px] font-semibold">{title}</h2>
          <button onClick={onClose} aria-label="Close" className="rounded p-1 text-ink-3 hover:bg-rule-2">✕</button>
        </header>
        <div className="flex flex-col gap-4 px-5 py-4">{children}</div>
        {footer && <footer className="flex justify-end gap-2 border-t border-rule-2 px-5 py-3">{footer}</footer>}
      </div>
    </div>
  );
}

export function Drawer({ title, onClose, children }: { title: ReactNode; onClose: () => void; children: ReactNode }) {
  useEscape(onClose);
  return (
    <div className="fixed inset-0 z-50 bg-ink/30" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <aside role="dialog" aria-modal="true" className="drawer absolute right-0 top-0 flex h-full w-full max-w-xl flex-col bg-surface shadow-2xl">
        <header className="flex items-start justify-between gap-3 border-b border-rule px-5 py-3">
          <div className="min-w-0 text-[15px] font-semibold">{title}</div>
          <button onClick={onClose} aria-label="Close" className="rounded p-1 text-ink-3 hover:bg-rule-2">✕</button>
        </header>
        <div className="flex-1 overflow-y-auto px-5 py-4">{children}</div>
      </aside>
    </div>
  );
}

/* ---------- small data pieces ---------- */
export function KV({ k, children }: { k: string; children: ReactNode }) {
  return <div className="flex flex-col gap-0.5"><dt className="text-xs text-ink-3">{k}</dt><dd className="text-[13px]">{children}</dd></div>;
}
export function Meter({ value, tone = "signal" }: { value: number; tone?: "signal" | "verified" | "caution" | "alarm" }) {
  const c = { signal: "bg-signal", verified: "bg-verified", caution: "bg-caution", alarm: "bg-alarm" }[tone];
  return (
    <div className="h-1.5 w-full rounded-full bg-rule-2" role="meter" aria-valuenow={Math.round(value * 100)} aria-valuemin={0} aria-valuemax={100}>
      <div className={cx("h-full rounded-full", c)} style={{ width: `${Math.max(0, Math.min(1, value)) * 100}%` }} />
    </div>
  );
}
export function Table({ head, children, empty }: { head: ReactNode[]; children: ReactNode; empty?: ReactNode }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] text-left text-[13px]">
        <thead><tr className="border-b border-rule text-xs text-ink-3">{head.map((h, i) => <th key={i} className="px-4 py-2 font-medium">{h}</th>)}</tr></thead>
        <tbody className="[&>tr]:border-b [&>tr]:border-rule-2 [&>tr:last-child]:border-0">{children}</tbody>
      </table>
      {empty}
    </div>
  );
}
export const td = "px-4 py-2.5 align-top";

export function Json({ value }: { value: unknown }) {
  return <pre className="num max-h-72 overflow-auto rounded-md bg-paper p-3 text-xs leading-relaxed">{JSON.stringify(value, null, 2)}</pre>;
}

export function Confirm({ title, children, confirm, onConfirm, onClose, busy, danger }: { title: string; children: ReactNode; confirm: string; onConfirm: () => void; onClose: () => void; busy?: boolean; danger?: boolean }) {
  return (
    <Modal title={title} onClose={onClose} footer={<><Button onClick={onClose}>Cancel</Button><Button variant={danger ? "danger" : "primary"} busy={busy} onClick={onConfirm}>{confirm}</Button></>}>
      <div className="text-[13px] text-ink-2">{children}</div>
    </Modal>
  );
}

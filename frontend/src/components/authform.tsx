"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { useAuth } from "@/lib/auth";
import { Button, errText, Field, Input } from "./ui";

export function AuthForm({ mode }: { mode: "login" | "signup" }) {
  const { login, signup } = useAuth();
  const router = useRouter();
  const [v, setV] = useState({ email: "", password: "", name: "", organization_name: "" });
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement>) => setV({ ...v, [k]: e.target.value });

  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(null);
    try {
      if (mode === "login") await login(v.email, v.password); else await signup(v);
      router.replace("/overview");
    } catch (x) { setErr(errText(x)); } finally { setBusy(false); }
  }

  return (
    <div className="grid min-h-screen lg:grid-cols-[1.1fr_1fr]">
      <section className="hidden flex-col justify-between bg-rail p-12 text-white lg:flex">
        <div className="display text-3xl">ProductOS</div>
        <div className="max-w-md">
          <p className="display text-[34px] leading-[1.15]">Every recommendation points back to something a customer said, or something you measured.</p>
          <p className="mt-5 text-[14px] text-white/65">Ask a question. Agents read feedback, analytics, engineering and market data. Nothing leaves the system until a person approves it.</p>
        </div>
        <div className="text-xs text-white/45">Evidence first. Approval before action.</div>
      </section>
      <section className="flex items-center justify-center px-6 py-12">
        <form onSubmit={submit} className="flex w-full max-w-sm flex-col gap-4">
          <h1 className="display text-[28px]">{mode === "login" ? "Sign in" : "Create your organization"}</h1>
          {mode === "signup" && <>
            <Field label="Your name"><Input required value={v.name} onChange={set("name")} autoComplete="name" /></Field>
            <Field label="Organization name"><Input required value={v.organization_name} onChange={set("organization_name")} autoComplete="organization" /></Field>
          </>}
          <Field label="Work email"><Input type="email" required value={v.email} onChange={set("email")} autoComplete="email" /></Field>
          <Field label="Password" hint={mode === "signup" ? "At least 8 characters." : undefined}>
            <Input type="password" required minLength={mode === "signup" ? 8 : 1} value={v.password} onChange={set("password")} autoComplete={mode === "login" ? "current-password" : "new-password"} />
          </Field>
          {err && <p role="alert" className="rounded-md bg-alarm-soft px-3 py-2 text-[13px] text-alarm">{err}</p>}
          <Button type="submit" variant="primary" busy={busy} className="h-10">{mode === "login" ? "Sign in" : "Create organization"}</Button>
          <p className="text-[13px] text-ink-2">
            {mode === "login" ? <>New here? <Link className="text-signal underline" href="/signup">Create an organization</Link></> : <>Already have an account? <Link className="text-signal underline" href="/login">Sign in</Link></>}
          </p>
        </form>
      </section>
    </div>
  );
}

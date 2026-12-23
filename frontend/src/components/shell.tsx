"use client";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { useAuth } from "@/lib/auth";
import { get } from "@/lib/api";
import type { Approval } from "@/lib/types";
import { cx, Loading } from "./ui";

const NAV = [
  { href: "/chat", label: "New chat" },
  { href: "/overview", label: "Overview" },
  { href: "/signals", label: "Signal Intelligence" },
  { href: "/opportunities", label: "Opportunities" },
  { href: "/experiments", label: "Experiments", badge: true },
  { href: "/agents", label: "Agent Activity" },
  { href: "/integrations", label: "Integrations" },
  { href: "/evaluation", label: "Evaluation & Quality" },
  { href: "/settings", label: "Settings & Governance" },
];

export function Shell({ children }: { children: ReactNode }) {
  const { ready, authed, me, workspace, workspaceId, setWorkspaceId, logout } = useAuth();
  const path = usePathname();
  const bare = path === "/chat"; // the chat screen fills the whole area, with no page padding or width limit
  const router = useRouter();
  const [menu, setMenu] = useState(false);

  useEffect(() => { if (ready && !authed) router.replace("/login"); }, [ready, authed, router]);
  useEffect(() => setMenu(false), [path]);

  const pending = useQuery({
    queryKey: ["approvals", workspaceId, "pending"],
    queryFn: () => get<Approval[]>("/approvals", { workspace_id: workspaceId, status: "pending" }),
    enabled: !!workspaceId, refetchInterval: 20_000,
  });

  if (!ready || !authed || !me) return <div className="min-h-screen"><Loading what="Opening your workspace" /></div>;

  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[232px_1fr]">
      <header className="flex items-center justify-between bg-rail px-4 py-2.5 text-white lg:hidden">
        <span className="display text-lg">ProductOS</span>
        <button onClick={() => setMenu((m) => !m)} aria-expanded={menu} className="rounded border border-white/30 px-2.5 py-1 text-xs">Menu</button>
      </header>

      <aside className={cx("bg-rail text-white lg:sticky lg:top-0 lg:flex lg:h-screen lg:flex-col", menu ? "block" : "hidden lg:flex")}>
        <div className="hidden px-5 pb-4 pt-6 lg:block">
          <div className="display text-[22px] leading-none">ProductOS</div>
          <div className="mt-1 text-xs text-white/55">{me.organization.name}</div>
        </div>
        <div className="px-4 pb-3 pt-3 lg:pt-0">
          <label className="mb-1 block text-[11px] text-white/55" htmlFor="ws">Workspace</label>
          <select id="ws" value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}
            className="w-full rounded border border-white/20 bg-rail-2 px-2 py-1.5 text-[13px] text-white">
            {me.workspaces.map((w) => <option key={w.id} value={w.id}>{w.name}</option>)}
          </select>
        </div>
        <nav className="flex-1 overflow-y-auto px-2 py-2" aria-label="Main">
          {NAV.map((n) => {
            const on = path === n.href || path.startsWith(n.href + "/");
            const count = n.badge ? pending.data?.length ?? 0 : 0;
            return (
              <Link key={n.href} href={n.href} aria-current={on ? "page" : undefined}
                onClick={n.href === "/chat" && path === "/chat" ? (e) => { e.preventDefault(); router.push(`/chat?n=${Date.now()}`); } : undefined}
                className={cx("mb-0.5 flex items-center justify-between rounded px-3 py-2 text-[13.5px]", on ? "bg-white/12 font-semibold text-white" : "text-white/70 hover:bg-white/8 hover:text-white")}>
                <span className="flex items-center gap-2">
                  {n.href === "/chat" && <span aria-hidden className="grid size-5 place-items-center rounded-full bg-white/15 text-[14px] leading-none">+</span>}
                  {n.label}
                </span>
                {count > 0 && <span className="num rounded-full bg-caution-soft px-1.5 text-[11px] text-caution" title="Approvals waiting for a decision">{count}</span>}
              </Link>
            );
          })}
        </nav>
        <div className="border-t border-white/10 px-4 py-3 text-[12px]">
          <div className="truncate font-medium">{me.user.name}</div>
          <div className="truncate text-white/55">{me.user.email} · {me.role}</div>
          <button onClick={logout} className="mt-2 text-white/70 underline hover:text-white">Sign out</button>
        </div>
      </aside>

      <main className={cx("min-w-0", !bare && "px-4 py-6 sm:px-8 lg:py-8")}>
        <div className={bare ? undefined : "mx-auto max-w-[1180px]"}>
          {workspace ? children : <p className="text-[13px] text-ink-2">This account has no workspace yet. Ask an admin to create one.</p>}
        </div>
      </main>
    </div>
  );
}

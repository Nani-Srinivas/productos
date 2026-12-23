"use client";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { get, getToken, post, setToken } from "./api";
import { ROLES, type Me, type Role, type TokenResponse, type Workspace } from "./types";

const WS_KEY = "productos.workspace";

interface AuthCtx {
  ready: boolean;
  authed: boolean;
  me: Me | undefined;
  role: Role;
  workspace: Workspace | undefined;
  workspaceId: string;
  setWorkspaceId: (id: string) => void;
  can: (min: Role) => boolean;
  login: (email: string, password: string) => Promise<void>;
  signup: (v: { email: string; password: string; name: string; organization_name: string }) => Promise<void>;
  logout: () => void;
}
const Ctx = createContext<AuthCtx | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [token, setTok] = useState<string | null>(null);
  const [ready, setReady] = useState(false);
  const [wsId, setWsId] = useState<string>("");

  useEffect(() => {
    setTok(getToken());
    try { setWsId(window.localStorage.getItem(WS_KEY) ?? ""); } catch { /* ignore */ }
    setReady(true);
  }, []);

  const meQ = useQuery({ queryKey: ["me", token], queryFn: () => get<Me>("/auth/me"), enabled: !!token, staleTime: 60_000 });
  const me = meQ.data;
  const workspace = me?.workspaces.find((w) => w.id === wsId) ?? me?.workspaces[0];

  const setWorkspaceId = useCallback((id: string) => {
    setWsId(id);
    try { window.localStorage.setItem(WS_KEY, id); } catch { /* ignore */ }
  }, []);

  const afterAuth = useCallback((r: TokenResponse) => {
    setToken(r.access_token);
    setTok(r.access_token);
    setWorkspaceId(r.workspace.id);
    qc.clear();
  }, [qc, setWorkspaceId]);

  const value = useMemo<AuthCtx>(() => {
    const role: Role = me?.role ?? "viewer";
    return {
      ready: ready && (!token || !meQ.isPending),
      authed: !!token,
      me,
      role,
      workspace,
      workspaceId: workspace?.id ?? "",
      setWorkspaceId,
      can: (min) => ROLES.indexOf(role) >= ROLES.indexOf(min),
      login: async (email, password) => afterAuth(await post<TokenResponse>("/auth/login", { email, password })),
      signup: async (v) => afterAuth(await post<TokenResponse>("/auth/signup", v)),
      logout: () => { setToken(null); setTok(null); qc.clear(); window.location.assign("/login"); },
    };
  }, [ready, token, meQ.isPending, me, workspace, setWorkspaceId, afterAuth, qc]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthCtx {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}

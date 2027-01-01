"use client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { AuthProvider } from "@/lib/auth";
import { ToastProvider } from "./toast";
import { EvidenceProvider } from "./evidence";
import { ApiError } from "@/lib/api";
import { ApiGate } from "./api-gate";

export function Providers({ children }: { children: ReactNode }) {
  const [qc] = useState(() => new QueryClient({
    defaultOptions: { queries: { staleTime: 15_000, refetchOnWindowFocus: false, retry: (n, e) => !(e instanceof ApiError && e.status < 500 && e.status !== 0) && n < 2 } },
  }));
  return (
    <QueryClientProvider client={qc}>
      <ApiGate>
        <AuthProvider><ToastProvider><EvidenceProvider>{children}</EvidenceProvider></ToastProvider></AuthProvider>
      </ApiGate>
    </QueryClientProvider>
  );
}

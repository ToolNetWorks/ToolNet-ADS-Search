"use client";

import Link from "next/link";
import { ArrowLeft, RefreshCw, AlertTriangle } from "lucide-react";
import { safeInternalPath } from "@/context/AuthContext";

export type DetailErrorAction = "login" | "retry";

export interface DetailErrorState {
  title: string;
  description: string;
  code?: string;
  action: DetailErrorAction;
}

function loginHrefForCurrentPage(): string {
  if (typeof window === "undefined") return "/login";
  const returnTo = safeInternalPath(
    `${window.location.pathname}${window.location.search}${window.location.hash}`,
  );
  return returnTo ? `/login?next=${encodeURIComponent(returnTo)}` : "/login";
}

interface AdDetailErrorStateProps {
  error: DetailErrorState;
  onRetry: () => void;
}

export function AdDetailErrorState({ error, onRetry }: AdDetailErrorStateProps) {
  return (
    <div className="space-y-4">
      <Link
        href="/"
        className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-700 hover:text-zinc-950"
      >
        <ArrowLeft className="h-3.5 w-3.5" /> Quay lại thư viện
      </Link>
      <div className="rounded-xl border border-zinc-200 bg-white p-6">
        <div className="flex items-start gap-2.5">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
          <div className="min-w-0 space-y-1.5">
            <div className="text-sm font-semibold text-zinc-950">{error.title}</div>
            <p className="text-xs text-zinc-600">{error.description}</p>
            {error.code && (
              <p className="font-mono text-[11px] text-zinc-500">Mã: {error.code}</p>
            )}
          </div>
        </div>
        <div className="mt-4 flex flex-wrap gap-2">
          {error.action === "login" ? (
            <Link
              href={loginHrefForCurrentPage()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
            >
              Đăng nhập lại
            </Link>
          ) : (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
            >
              <RefreshCw className="h-3.5 w-3.5" /> Thử lại
            </button>
          )}
          <Link
            href="/"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
          >
            Quay lại thư viện
          </Link>
        </div>
      </div>
    </div>
  );
}
"use client";

import React from "react";
import { Badge } from "@/components/ui";

interface SearchSummaryProps {
  viewMode: "discovery" | "search";
  freshnessLabel: string | null;
  itemCount: number;
  aiSuggestionNote: string | null;
  errorMsg: string | null;
}

export function SearchSummary({
  viewMode,
  freshnessLabel,
  itemCount,
  aiSuggestionNote,
  errorMsg,
}: SearchSummaryProps) {
  return (
    <div className="space-y-2">
      {/* Mode Summary Banner */}
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-3.5 py-2 text-sm text-[var(--color-text-secondary)]">
        <span className="inline-flex items-center gap-2">
          <svg
            className="h-3.5 w-3.5 shrink-0 text-[var(--color-primary)]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M4 7v10c0 2.2 1.3 4.3 3.3 5.1M9 18c2.8 0 6.4-1 7.9-3M21 11V7c0-2.2-1.8-4-4-4H8.1c-2.2 0-4 1.8-4 4v10"
            />
          </svg>
          <Badge
            variant={viewMode === "discovery" ? "subtle" : "primary"}
            size="xs"
          >
            {viewMode === "discovery" ? "Khám phá quảng cáo" : "Kết quả tìm kiếm"}
          </Badge>
        </span>
        <span className="tabular-nums text-xs text-[var(--color-text-tertiary)]">
          {freshnessLabel ? `Quan sát gần nhất: ${freshnessLabel} • ` : ""}
          {itemCount} quảng cáo đang hiển thị
        </span>
      </div>

      {/* AI Suggestion Note */}
      {aiSuggestionNote && (
        <div className="rounded-lg border border-[var(--color-neutral-800)] bg-[var(--color-neutral-900)] px-3.5 py-2 text-xs font-medium text-white">
          {aiSuggestionNote}
        </div>
      )}

      {/* Error Message */}
      {errorMsg && (
        <div className="flex items-center gap-2 rounded-lg border border-[var(--color-warning-border)] bg-[var(--color-warning-subtle)] px-3.5 py-2.5 text-sm font-medium text-[var(--color-warning-text)]">
          <svg
            className="h-4 w-4 shrink-0"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z"
            />
          </svg>
          <span>{errorMsg}</span>
        </div>
      )}
    </div>
  );
}
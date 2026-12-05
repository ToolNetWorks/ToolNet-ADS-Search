"use client";

import React from "react";
import { AdCardV2 } from "@/components/ads/AdCardV2";
import { Button } from "@/components/ui";
import { GridSkeleton } from "@/components/ui";
import { EmptySearchState, ErrorState } from "@/components/ui";
import { cn } from "@/lib/cn";
import type { LocalSearchAd } from "@/types/api";

interface SearchResultsProps {
  items: LocalSearchAd[];
  busy: boolean;
  loadingMore: boolean;
  hasMore: boolean;
  nextCursor: string | null;
  errorMsg: string | null;
  onFindSimilar: (ad: LocalSearchAd) => void;
  onLoadMore: () => void;
  onRetry: () => void;
  onRefresh: () => void;
}

export function SearchResults({
  items,
  busy,
  loadingMore,
  hasMore,
  nextCursor,
  errorMsg,
  onFindSimilar,
  onLoadMore,
  onRetry,
  onRefresh,
}: SearchResultsProps) {
  // Show skeleton while loading initial results
  if (busy) {
    return <GridSkeleton items={6} cols={3} />;
  }

  // Show error state if there's an error and no items
  if (errorMsg && items.length === 0) {
    return (
      <ErrorState
        title="Không thể tải quảng cáo"
        message={errorMsg}
        onRetry={onRetry}
        variant="card"
      />
    );
  }

  // Show empty state if no items and not loading
  if (items.length === 0 && !busy && !errorMsg) {
    return (
      <EmptySearchState
        onClearFilters={onRefresh}
      />
    );
  }

  return (
    <div className="space-y-4">
      {/* Results Grid */}
      <div
        className={cn(
          "grid gap-4",
          "grid-cols-1",
          "sm:grid-cols-2",
          "md:grid-cols-2",
          "lg:grid-cols-3",
          "xl:grid-cols-4",
          "2xl:grid-cols-5"
        )}
        role="list"
        aria-label="Kết quả quảng cáo"
      >
        {items.map((ad) => (
          <AdCardV2
            key={`${ad.platform}:${ad.library_id}`}
            ad={ad}
            onFindSimilar={onFindSimilar}
          />
        ))}
      </div>

      {/* Load More / Pagination */}
      {hasMore && nextCursor && (
        <div className="flex flex-col items-center gap-2 pt-3">
          {loadingMore && (
            <div className="inline-flex items-center gap-2 text-sm text-[var(--color-text-tertiary)]">
              <svg
                className="h-4 w-4 animate-spin text-[var(--color-primary)]"
                xmlns="http://www.w3.org/2000/svg"
                fill="none"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <circle
                  className="opacity-25"
                  cx="12"
                  cy="12"
                  r="10"
                  stroke="currentColor"
                  strokeWidth="4"
                />
                <path
                  className="opacity-75"
                  fill="currentColor"
                  d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                />
              </svg>
              Đang tải thêm quảng cáo...
            </div>
          )}
          <Button
            variant="outline"
            size="md"
            onClick={onLoadMore}
            disabled={busy || loadingMore}
            className="w-full sm:w-auto"
          >
            {(busy || loadingMore) && (
              <svg
                className="h-3.5 w-3.5 animate-spin"
                xmlns="http://www.w3.org/2000/svg"
                fill="none"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <circle
                  className="opacity-25"
                  cx="12"
                  cy="12"
                  r="10"
                  stroke="currentColor"
                  strokeWidth="4"
                />
                <path
                  className="opacity-75"
                  fill="currentColor"
                  d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                />
              </svg>
            )}
            Tải thêm quảng cáo
          </Button>
        </div>
      )}
    </div>
  );
}
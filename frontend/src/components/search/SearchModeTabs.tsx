"use client";

import React from "react";
import { Button } from "@/components/ui";
import { cn } from "@/lib/cn";
import type { DiscoveryTab } from "@/types/api";

const DISCOVERY_TABS: Array<{ id: DiscoveryTab; label: string; hint: string }> = [
  { id: "all", label: "Tất cả quảng cáo", hint: "Khám phá quảng cáo công khai" },
  { id: "new_5d", label: "Quảng cáo mới", hint: "Quảng cáo mới xác minh trong 5 ngày gần đây" },
  { id: "active", label: "Đang hoạt động", hint: "Các mẫu quảng cáo đang chạy thực tế" },
  { id: "ready_to_scale", label: "Tiềm năng mở rộng", hint: "Quảng cáo có tín hiệu Scaling Score đạt ngưỡng" },
  { id: "weekly_breakout", label: "Đang bứt phá", hint: "Quảng cáo có tốc độ tăng trưởng bứt phá" },
];

const MEDIA_FORMAT_CHIPS = [
  { id: "all" as const, label: "Tất cả định dạng", aria: "Tất cả định dạng creative" },
  { id: "video" as const, label: "Video", aria: "Lọc định dạng media Video" },
  { id: "image" as const, label: "Hình ảnh", aria: "Lọc quảng cáo media ảnh" },
];

import type { LocalSortField } from "@/types/api";

interface SearchModeTabsProps {
  viewMode: "discovery" | "search";
  tab: DiscoveryTab;
  onTabChange: (tab: DiscoveryTab) => void;
  mediaType: "all" | "image" | "video";
  onMediaTypeChange: (type: "all" | "image" | "video") => void;
  busy: boolean;
  onRefresh: () => void;
  keyword: string;
  sortBy: LocalSortField;
  sortDirection: "asc" | "desc";
  onSortChange: (sortBy: LocalSortField) => void;
  onSortDirectionChange: (direction: "asc" | "desc") => void;
  onBackToDiscovery: () => void;
  canUseRelevanceSort: boolean;
}

const SORT_OPTIONS = [
  { value: "last_seen_at", label: "Mới cập nhật nhất" },
  { value: "start_date", label: "Mới xuất bản / Bắt đầu" },
  { value: "relevance", label: "Liên quan nhất" },
  { value: "running_days", label: "Thời gian chạy dài nhất" },
  { value: "similar_creative_count", label: "Nhiều creative tương đồng nhất" },
  { value: "burst_index", label: "Tăng trưởng nhanh nhất (Burst)" },
  { value: "scaling_score", label: "Scaling Score cao nhất" },
  { value: "first_seen_at", label: "Phát hiện sớm nhất" },
];

export function SearchModeTabs({
  viewMode,
  tab,
  onTabChange,
  mediaType,
  onMediaTypeChange,
  busy,
  onRefresh,
  keyword,
  sortBy,
  sortDirection,
  onSortChange,
  onSortDirectionChange,
  onBackToDiscovery,
  canUseRelevanceSort,
}: SearchModeTabsProps) {
  return (
    <div className="space-y-3">
      {/* Discovery Tabs + Format Chips + Refresh */}
      <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Chế độ khám phá">
          {DISCOVERY_TABS.map((item) => {
            const active = tab === item.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={active}
                title={item.hint}
                onClick={() => onTabChange(item.id)}
                className={cn(
                  "rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors",
                  active
                    ? "border-[var(--color-primary)] bg-[var(--color-primary)] text-[var(--color-primary-on)]"
                    : "border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)]"
                )}
              >
                {item.label}
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {MEDIA_FORMAT_CHIPS.map((fmt) => {
            const active = mediaType === fmt.id;
            return (
              <button
                key={fmt.id}
                type="button"
                aria-label={fmt.aria}
                aria-pressed={active}
                onClick={() => onMediaTypeChange(fmt.id)}
                className={cn(
                  "rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors",
                  active
                    ? "border-[var(--color-primary-border)] bg-[var(--color-primary-subtle)] text-[var(--color-primary-text)]"
                    : "border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)]"
                )}
              >
                {fmt.label}
              </button>
            );
          })}

          <Button
            variant="outline"
            size="sm"
            onClick={onRefresh}
            disabled={busy}
            className="border-[var(--color-primary)] text-[var(--color-primary)] hover:bg-[var(--color-primary-subtle)]"
          >
            <svg
              className={cn("h-3.5 w-3.5", busy && "animate-spin")}
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"
              />
            </svg>
            Làm mới quảng cáo
          </Button>
        </div>
      </div>

      {/* Search Mode Controls */}
      {viewMode === "search" && (
        <div className="flex flex-col gap-2 rounded-xl border border-[var(--color-primary-border)] bg-[var(--color-primary-subtle)] p-3 sm:flex-row sm:items-center sm:justify-between">
          <span className="text-sm font-medium text-[var(--color-primary-text)]">
            Đang hiển thị kết quả Tìm kiếm quảng cáo {keyword.trim() ? `cho “${keyword.trim()}”` : "theo bộ lọc"}
          </span>
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={canUseRelevanceSort ? sortBy : sortBy === "relevance" ? "last_seen_at" : sortBy}
              onChange={(e) => onSortChange(e.target.value as LocalSortField)}
              className="rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-text-primary)] focus:border-[var(--color-focus)] focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)]"
            >
              {SORT_OPTIONS.map((opt) => (
                <option
                  key={opt.value}
                  value={opt.value}
                  disabled={opt.value === "relevance" && !canUseRelevanceSort}
                >
                  {opt.label}
                </option>
              ))}
            </select>
            <Button
              variant="ghost"
              size="sm"
              onClick={() => onSortDirectionChange(sortDirection === "desc" ? "asc" : "desc")}
              className="gap-1"
            >
              <svg
                className="h-3.5 w-3.5"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 4h13M3 8h13M3 12h13M3 16h13" />
              </svg>
              {sortDirection === "desc" ? "Giảm dần" : "Tăng dần"}
            </Button>
            <Button
              variant="subtle"
              size="sm"
              onClick={onBackToDiscovery}
            >
              Quay lại Khám phá
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
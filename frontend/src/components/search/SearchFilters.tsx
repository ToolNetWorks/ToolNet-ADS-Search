"use client";

import React from "react";
import { X } from "lucide-react";
import { Badge, Button, Input, Select } from "@/components/ui";
import { cn } from "@/lib/cn";
import type { LocalActiveStatusFilter, MetaPlatformId } from "@/types/api";
import { ALL_META_PLATFORMS } from "@/lib/format";

interface ActiveFilter {
  key: string;
  label: string;
  value: string;
  onRemove: () => void;
}

interface SearchFiltersProps {
  // Keyword search
  keyword: string;
  onKeywordChange: (value: string) => void;
  exactMatch: boolean;
  onExactMatchChange: (value: boolean) => void;
  onClearKeyword: () => void;

  // Platform filters
  selectedPlatforms: MetaPlatformId[];
  onTogglePlatform: (platform: MetaPlatformId) => void;
  matchAllPlatforms: boolean;
  onMatchAllPlatformsChange: (value: boolean) => void;
  onClearPlatforms: () => void;

  // Advanced filters
  filtersOpen: boolean;
  onFiltersOpenChange: (open: boolean) => void;
  country: string;
  onCountryChange: (value: string) => void;
  mediaType: "all" | "image" | "video";
  onMediaTypeChange: (value: "all" | "image" | "video") => void;
  activeStatus: LocalActiveStatusFilter;
  onActiveStatusChange: (value: LocalActiveStatusFilter) => void;
  fanpageName: string;
  onFanpageNameChange: (value: string) => void;
  domainInput: string;
  onDomainInputChange: (value: string) => void;
  domainMode: "exact" | "fuzzy";
  onDomainModeChange: (value: "exact" | "fuzzy") => void;
  minRunningDays: string;
  onMinRunningDaysChange: (value: string) => void;
  burstMin: string;
  onBurstMinChange: (value: string) => void;
  scalingMin: string;
  onScalingMinChange: (value: string) => void;
  duplicateMin: string;
  onDuplicateMinChange: (value: string) => void;

  // Permissions
  canAdvanced: boolean;

  // Active filters display
  activeFilters: ActiveFilter[];
  onClearAllFilters: () => void;

  // Loading states
  busy: boolean;
  loadingMore: boolean;

  // Actions
  onSearch: (e: React.FormEvent) => void;
  onRefresh: () => void;
}

export function SearchFilters({
  keyword,
  onKeywordChange,
  exactMatch,
  onExactMatchChange,
  onClearKeyword,
  selectedPlatforms,
  onTogglePlatform,
  matchAllPlatforms,
  onMatchAllPlatformsChange,
  onClearPlatforms,
  filtersOpen,
  onFiltersOpenChange,
  country,
  onCountryChange,
  mediaType,
  onMediaTypeChange,
  activeStatus,
  onActiveStatusChange,
  fanpageName,
  onFanpageNameChange,
  domainInput,
  onDomainInputChange,
  domainMode,
  onDomainModeChange,
  minRunningDays,
  onMinRunningDaysChange,
  burstMin,
  onBurstMinChange,
  scalingMin,
  onScalingMinChange,
  duplicateMin,
  onDuplicateMinChange,
  canAdvanced,
  activeFilters,
  onClearAllFilters,
  busy,
  loadingMore,
  onSearch,
  onRefresh,
}: SearchFiltersProps) {
  const hasActiveFilters = activeFilters.length > 0;

  return (
    <div className="space-y-4">
      {/* Search Input Row */}
      <form className="flex flex-col gap-2 sm:flex-row" onSubmit={onSearch}>
        <div className="relative flex-1">
          <svg
            className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-[var(--color-text-quaternary)]"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
            aria-hidden="true"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
            />
          </svg>
          <input
            type="text"
            value={keyword}
            onChange={(e) => onKeywordChange(e.target.value)}
            placeholder="Nhập từ khóa sản phẩm, brand, Fanpage, domain hoặc Library ID (VD: Dép nam, Thịt trâu gác bếp)..."
            className="w-full rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] py-2.5 pl-10 pr-12 text-sm text-[var(--color-text-primary)] placeholder:text-[var(--color-text-quaternary)] focus:border-[var(--color-focus)] focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)] transition-colors"
          />
          {keyword && (
            <button
              type="button"
              aria-label="Xóa từ khóa"
              onClick={onClearKeyword}
              className="absolute right-3 top-1/2 -translate-y-1/2 rounded p-0.5 text-[var(--color-text-quaternary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] transition-colors"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>

        <label className="inline-flex cursor-pointer items-center gap-2 shrink-0 rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] px-3 py-2.5 text-xs font-medium text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-100)]">
          <input
            type="checkbox"
            checked={exactMatch}
            onChange={(e) => onExactMatchChange(e.target.checked)}
            className="h-3.5 w-3.5 rounded border-[var(--color-border-default)] text-[var(--color-primary)] focus:ring-[var(--color-primary)]"
          />
          Khớp chính xác
        </label>

        <Button
          type="submit"
          disabled={busy}
          size="md"
          className="shrink-0"
        >
          {busy ? (
            <>
              <svg
                className="h-4 w-4 animate-spin"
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
              <span>Đang tìm...</span>
            </>
          ) : (
            <>
              <svg
                className="h-4 w-4"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z"
                />
              </svg>
              Tìm kiếm
            </>
          )}
        </Button>
      </form>

      {/* Platform Filter Chips */}
      <div className="flex flex-wrap items-center gap-1.5">
        <span className="text-xs font-medium text-[var(--color-text-tertiary)]">Nền tảng:</span>
        <button
          type="button"
          onClick={onClearPlatforms}
          className={cn(
            "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors",
            selectedPlatforms.length === 0
              ? "border-[var(--color-primary)] bg-[var(--color-primary)] text-[var(--color-primary-on)]"
              : "border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)]"
          )}
        >
          Tất cả nền tảng
        </button>
        {ALL_META_PLATFORMS.map((p) => {
          const active = selectedPlatforms.includes(p.id);
          return (
            <button
              key={p.id}
              type="button"
              onClick={() => onTogglePlatform(p.id)}
              className={cn(
                "rounded-md border px-2.5 py-1 text-xs font-medium transition-colors",
                active
                  ? "border-[var(--color-primary)] bg-[var(--color-primary)] text-[var(--color-primary-on)]"
                  : "border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)]"
              )}
            >
              {p.label}
            </button>
          );
        })}
        {selectedPlatforms.length > 1 && (
          <label className="ml-2 inline-flex cursor-pointer items-center gap-1.5 text-xs text-[var(--color-text-tertiary)]">
            <input
              type="checkbox"
              checked={matchAllPlatforms}
              onChange={(e) => onMatchAllPlatformsChange(e.target.checked)}
              className="h-3.5 w-3.5 rounded border-[var(--color-border-default)] text-[var(--color-primary)] focus:ring-[var(--color-primary)]"
            />
            Khớp tất cả nền tảng đã chọn
          </label>
        )}
      </div>

      {/* Active Filters Display */}
      {hasActiveFilters && (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs font-medium text-[var(--color-text-tertiary)]">Đang lọc:</span>
          {activeFilters.map((filter) => (
            <Badge
              key={filter.key}
              variant="primary"
              size="sm"
              className="gap-1"
            >
              {filter.label}
              <button
                type="button"
                onClick={filter.onRemove}
                className="ml-0.5 rounded p-0.5 text-[var(--color-primary-text)] hover:bg-[var(--color-brand-100)]"
                aria-label={`Xóa bộ lọc ${filter.label}`}
              >
                <X className="h-3 w-3" />
              </button>
            </Badge>
          ))}
          <button
            type="button"
            onClick={onClearAllFilters}
            className="text-xs font-medium text-[var(--color-text-link)] hover:text-[var(--color-text-link-hover)]"
          >
            Xóa tất cả
          </button>
        </div>
      )}

      {/* Advanced Filters Toggle */}
      <button
        type="button"
        onClick={() => onFiltersOpenChange(!filtersOpen)}
        className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)] transition-colors"
      >
        <svg
          className={cn("h-3.5 w-3.5 transition-transform", filtersOpen && "rotate-180")}
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M4 6h16M4 12h16M4 18h16"
          />
        </svg>
        Bộ lọc nâng cao
      </button>

      {/* Collapsible Advanced Filters */}
      {filtersOpen && (
        <div className="grid gap-3 rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] p-4 sm:grid-cols-2 lg:grid-cols-4 animate-slide-in-from-top">
          <div>
            <Input
              label="Quốc gia (ISO2)"
              placeholder="VN, US..."
              value={country}
              onChange={(e) => onCountryChange(e.target.value.toUpperCase())}
              maxLength={3}
            />
          </div>
          <div>
            <Select
              label="Loại creative"
              value={mediaType}
              onChange={(e) => onMediaTypeChange(e.target.value as "all" | "image" | "video")}
              options={[
                { value: "all", label: "Tất cả (Ảnh & Video)" },
                { value: "image", label: "Chỉ Ảnh" },
                { value: "video", label: "Chỉ Video" },
              ]}
            />
          </div>
          <div>
            <Select
              label="Trạng thái chạy"
              value={activeStatus}
              onChange={(e) => onActiveStatusChange(e.target.value as LocalActiveStatusFilter)}
              options={[
                { value: "all", label: "Tất cả trạng thái" },
                { value: "active", label: "Đang chạy" },
                { value: "inactive", label: "Đã dừng" },
              ]}
            />
          </div>
          <div>
            <Input
              label="Tên Fanpage"
              placeholder="Tìm theo Fanpage..."
              value={fanpageName}
              onChange={(e) => onFanpageNameChange(e.target.value)}
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--color-text-tertiary)]">Domain sản phẩm</label>
            <div className="flex gap-1">
              <Input
                placeholder="shop.vn"
                value={domainInput}
                onChange={(e) => onDomainInputChange(e.target.value)}
                className="flex-1"
              />
              <Select
                value={domainMode}
                onChange={(e) => onDomainModeChange(e.target.value as "exact" | "fuzzy")}
                options={[
                  { value: "fuzzy", label: "Gần đúng" },
                  { value: "exact", label: "Chính xác" },
                ]}
                className="w-32"
              />
            </div>
          </div>
          <div>
            <Input
              label="Số ngày chạy tối thiểu"
              type="number"
              min={1}
              placeholder="VD: 7"
              value={minRunningDays}
              onChange={(e) => onMinRunningDaysChange(e.target.value)}
            />
          </div>
          <div>
            <Input
              label={`Burst Index min ${!canAdvanced && "(Gói trả phí)"}`}
              type="number"
              min={0}
              max={100}
              step={0.1}
              disabled={!canAdvanced}
              placeholder="0 - 100"
              value={burstMin}
              onChange={(e) => onBurstMinChange(e.target.value)}
            />
          </div>
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--color-text-tertiary)]">
              Scaling / Creative min {!canAdvanced && "(Gói trả phí)"}
            </label>
            <div className="flex gap-1">
              <Input
                type="number"
                min={0}
                max={100}
                disabled={!canAdvanced}
                placeholder="Scale min"
                value={scalingMin}
                onChange={(e) => onScalingMinChange(e.target.value)}
                className="flex-1"
              />
              <Input
                type="number"
                min={0}
                disabled={!canAdvanced}
                placeholder="Trùng min"
                value={duplicateMin}
                onChange={(e) => onDuplicateMinChange(e.target.value)}
                className="flex-1"
              />
            </div>
          </div>
        </div>
      )}

      {/* Refresh Button */}
      <div className="flex items-center justify-end">
        <Button
          variant="outline"
          size="sm"
          onClick={onRefresh}
          disabled={busy || loadingMore}
          className="border-[var(--color-primary)] text-[var(--color-primary)] hover:bg-[var(--color-primary-subtle)]"
        >
          <svg
            className={cn("h-3.5 w-3.5", (busy || loadingMore) && "animate-spin")}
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
  );
}
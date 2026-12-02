"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertCircle,
  ArrowDownUp,
  ChevronDown,
  ChevronUp,
  Database,
  Film,
  Image as ImageIcon,
  Link2,
  Loader2,
  Search,
  SlidersHorizontal,
  Upload,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { ALL_META_PLATFORMS, formatShortDate } from "@/lib/format";
import { AdCard } from "@/components/ads/AdCard";
import type {
  DiscoveryTab,
  LocalActiveStatusFilter,
  LocalSearchAd,
  LocalSortDirection,
  LocalSortField,
  MetaPlatformId,
} from "@/types/api";

type InputMethod = "keyword" | "image" | "video_url";

const DISCOVERY_TABS: Array<{ id: DiscoveryTab; label: string; hint: string }> = [
  { id: "all", label: "Tất cả ADS", hint: "Kho nội bộ được phép truy cập" },
  { id: "new_5d", label: "ADS mới lên", hint: "Ngày bắt đầu đã xác minh trong 5 ngày" },
  { id: "ready_to_scale", label: "Sẵn sàng Scale", hint: "Tín hiệu creative & thời gian chạy" },
  { id: "weekly_breakout", label: "ADS bứt phá tuần", hint: "Cửa sổ tăng trưởng 7 ngày" },
];

const SORT_OPTIONS: Array<{ value: LocalSortField; label: string }> = [
  { value: "last_seen_at", label: "Mới cập nhật nhất" },
  { value: "start_date", label: "Mới xuất bản / Bắt đầu" },
  { value: "relevance", label: "Liên quan nhất" },
  { value: "running_days", label: "Thời gian chạy dài nhất" },
  { value: "similar_creative_count", label: "Nhiều creative tương đồng nhất" },
  { value: "burst_index", label: "Tăng trưởng nhanh nhất (Burst)" },
  { value: "scaling_score", label: "Scaling Score cao nhất" },
  { value: "first_seen_at", label: "Phát hiện sớm nhất" },
];

export function SearchWorkspace() {
  const { authenticated, loading: authLoading, subscription } = useAuth();
  const [inputMethod, setInputMethod] = useState<InputMethod>("keyword");

  // Query state — typing NEVER fires search; only form submit does.
  const [keyword, setKeyword] = useState("");
  const [exactMatch, setExactMatch] = useState(false);
  const [selectedPlatforms, setSelectedPlatforms] = useState<MetaPlatformId[]>([]);
  const [matchAllPlatforms, setMatchAllPlatforms] = useState(false);

  // Advanced collapsible filters
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [country, setCountry] = useState("");
  const [mediaType, setMediaType] = useState<"all" | "image" | "video">("all");
  const [activeStatus, setActiveStatus] = useState<LocalActiveStatusFilter>("all");
  const [fanpageName, setFanpageName] = useState("");
  const [domainInput, setDomainInput] = useState("");
  const [domainMode, setDomainMode] = useState<"exact" | "fuzzy">("fuzzy");
  const [minRunningDays, setMinRunningDays] = useState("");
  const [burstMin, setBurstMin] = useState("");
  const [scalingMin, setScalingMin] = useState("");
  const [duplicateMin, setDuplicateMin] = useState("");

  // Media / URL search inputs
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [videoUrlInput, setVideoUrlInput] = useState("");
  const [aiSuggestionNote, setAiSuggestionNote] = useState<string | null>(null);

  // Results state
  const [tab, setTab] = useState<DiscoveryTab>("all");
  const [sortBy, setSortBy] = useState<LocalSortField>("last_seen_at");
  const [sortDirection, setSortDirection] = useState<LocalSortDirection>("desc");
  const [items, setItems] = useState<LocalSearchAd[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [dataSourceKind, setDataSourceKind] = useState<"local" | "gateway" | "hybrid">("local");
  const [scopeNote, setScopeNote] = useState<string>(
    "Kho quảng cáo đọc trực tiếp dữ liệu đã lưu trong Neon; tìm kiếm từ khóa sẽ bổ sung từ Gateway khi cần.",
  );
  const [freshnessLabel, setFreshnessLabel] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const canAdvanced = subscription?.plan.can_use_advanced_filters ?? false;

  const buildFiltersPayload = useCallback(() => {
    return {
      country: country.trim() ? country.trim().toUpperCase() : null,
      publisher_platforms: selectedPlatforms,
      publisher_platform_match_all: matchAllPlatforms,
      media_type: mediaType,
      active_status: activeStatus,
      fanpage_name: fanpageName.trim() || null,
      domain: domainInput.trim() || null,
      domain_match_mode: domainMode,
      min_running_days: minRunningDays ? Number(minRunningDays) : null,
      ...(canAdvanced && burstMin ? { burst_index_min: Number(burstMin) } : {}),
      ...(canAdvanced && scalingMin ? { scaling_score_min: Number(scalingMin) } : {}),
      ...(canAdvanced && duplicateMin
        ? { duplicate_count_min: Number(duplicateMin) }
        : {}),
    };
  }, [
    country,
    selectedPlatforms,
    matchAllPlatforms,
    mediaType,
    activeStatus,
    fanpageName,
    domainInput,
    domainMode,
    minRunningDays,
    canAdvanced,
    burstMin,
    scalingMin,
    duplicateMin,
  ]);

  const executeDiscoveryFetch = useCallback(
    async ({
      activeTab,
      cursorVal = null,
      append = false,
      submittedKeyword = keyword.trim() || null,
      nextSort = sortBy,
      nextDir = sortDirection,
      useSearchEndpoint = false,
    }: {
      activeTab: DiscoveryTab;
      cursorVal?: string | null;
      append?: boolean;
      submittedKeyword?: string | null;
      nextSort?: LocalSortField;
      nextDir?: LocalSortDirection;
      useSearchEndpoint?: boolean;
    }) => {
      if (!authenticated) return;
      setBusy(true);
      setErrorMsg(null);
      try {
        const resolvedSort =
          nextSort === "relevance" && !submittedKeyword ? "last_seen_at" : nextSort;
        const filters = buildFiltersPayload();

        if (useSearchEndpoint && submittedKeyword) {
          const res = await customerApi.searchAds({
            keyword: submittedKeyword,
            mode: exactMatch ? "exact" : "keyword",
            exact_match: exactMatch,
            filters,
            sort_by: resolvedSort,
            sort_direction: nextDir,
            page_size: 20,
            cursor: cursorVal,
            discovery_tab: activeTab,
          });
          setItems((prev) => (append ? [...prev, ...res.items] : res.items));
          setNextCursor(res.next_cursor);
          setHasMore(res.has_more);
          setDataSourceKind(res.data_source);
          setScopeNote(
            res.data_source === "gateway"
              ? "Đã truy vấn trực tiếp từ Gateway và lưu vào kho Neon."
              : res.data_source === "hybrid"
                ? "Kết hợp kết quả đã lưu trong Neon và dữ liệu mới thu thập từ Gateway."
                : "Kết quả lấy từ dữ liệu đã lưu trong kho Neon (chỉ gọi Gateway khi cần).",
          );
          setFreshnessLabel(
            res.last_observed_at ? formatShortDate(res.last_observed_at) : null,
          );

          if (!append) {
            void customerApi
              .recordHistory({
                search_type: "keyword",
                keyword: submittedKeyword,
                publisher_platforms: selectedPlatforms,
                country: filters.country ?? undefined,
                mode: exactMatch ? "exact" : "keyword",
                returned_count: res.returned_count,
                status: res.returned_count > 0 ? "completed" : "empty",
                replay_query: {
                  provider: "toolzerhub",
                  country: filters.country ?? "VN",
                  keyword: submittedKeyword,
                  exact_match: exactMatch,
                  mode: exactMatch ? "exact" : "keyword",
                  ...(selectedPlatforms.length > 0
                    ? { publisher_platforms: selectedPlatforms }
                    : {}),
                },
              })
              .catch(() => null);
          }
        } else {
          const lib = await customerApi.browseLibrary({
            tab: activeTab,
            keyword: submittedKeyword,
            filters,
            sort_by: resolvedSort,
            sort_direction: nextDir,
            page_size: 20,
            cursor: cursorVal,
          });
          setItems((prev) => (append ? [...prev, ...lib.items] : lib.items));
          setNextCursor(lib.next_cursor);
          setHasMore(lib.has_more);
          setDataSourceKind("local");
          setScopeNote(
            lib.disclaimer ||
              "Kho quảng cáo đã lưu nội bộ trong Neon; không tự động gọi Gateway khi duyệt kho.",
          );
          const observedAt =
            lib.last_observed_at ?? lib.search_response?.last_observed_at ?? null;
          setFreshnessLabel(observedAt ? formatShortDate(observedAt) : null);
        }
      } catch (err) {
        if (!append) {
          setItems([]);
          setNextCursor(null);
          setHasMore(false);
        }
        if (err instanceof ApiClientError) {
          setErrorMsg(`${err.code}: ${err.message}`);
        } else {
          setErrorMsg("Không thể tải dữ liệu thư viện quảng cáo.");
        }
      } finally {
        setBusy(false);
      }
    },
    [authenticated, buildFiltersPayload, exactMatch, keyword, selectedPlatforms, sortBy, sortDirection],
  );

  useEffect(() => {
    if (authenticated) {
      void executeDiscoveryFetch({ activeTab: "all" });
    }
    // Load local library once after login
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  const togglePlatform = (platformId: MetaPlatformId) => {
    setSelectedPlatforms((prev) =>
      prev.includes(platformId)
        ? prev.filter((item) => item !== platformId)
        : [...prev, platformId],
    );
  };

  const handleSearchSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!authenticated) {
      setErrorMsg("Vui lòng đăng nhập để tìm kiếm trong kho ADS Intelligence.");
      return;
    }
    setAiSuggestionNote(null);

    if (inputMethod === "keyword") {
      await executeDiscoveryFetch({
        activeTab: tab,
        cursorVal: null,
        append: false,
        submittedKeyword: keyword.trim() || null,
        useSearchEndpoint: Boolean(keyword.trim()),
      });
      return;
    }

    if (inputMethod === "image") {
      if (!selectedFile) {
        setErrorMsg("Chọn ảnh sản phẩm (JPEG/PNG/WebP tối đa 10 MiB) trước khi tìm.");
        return;
      }
      setBusy(true);
      setErrorMsg(null);
      try {
        const res = await customerApi.searchImage(
          selectedFile,
          country.trim() ? country.trim().toUpperCase() : "VN",
        );
        const primary = res.recognition.keywords.primary_keyword;
        setAiSuggestionNote(
          primary
            ? `Nhận diện ảnh: "${primary}" (${res.recognition.recognition.product_category ?? "Chưa phân loại"})`
            : "Không đủ căn cứ xác định sản phẩm chính từ ảnh.",
        );
        setItems(res.local_search?.items ?? []);
        setHasMore(res.local_search?.has_more ?? false);
        setNextCursor(res.local_search?.next_cursor ?? null);
      } catch (err) {
        setItems([]);
        setNextCursor(null);
        setHasMore(false);
        setErrorMsg(
          err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Nhận diện ảnh thất bại.",
        );
      } finally {
        setBusy(false);
      }
      return;
    }

    // Video file or social/Reels URL
    setBusy(true);
    setErrorMsg(null);
    try {
      const targetCountry = country.trim() ? country.trim().toUpperCase() : "VN";
      if (videoUrlInput.trim()) {
        const res = await customerApi.searchVideoUrl(videoUrlInput.trim(), targetCountry);
        setAiSuggestionNote(
          res.url_recognition.recognition.product_name
            ? `Sản phẩm nhận diện từ URL: "${res.url_recognition.recognition.product_name}"`
            : "Video URL chưa xác định được sản phẩm rõ ràng.",
        );
        setItems(res.search_items);
        setHasMore(false);
        setNextCursor(null);
      } else if (selectedFile) {
        const res = await customerApi.searchVideoFile(selectedFile, targetCountry);
        setAiSuggestionNote(
          res.recognition.keywords.primary_keyword
            ? `Nhận diện video: "${res.recognition.keywords.primary_keyword}"`
            : "Video không đủ frame hoặc sản phẩm rõ ràng.",
        );
        setItems(res.local_search?.items ?? []);
        setHasMore(res.local_search?.has_more ?? false);
        setNextCursor(res.local_search?.next_cursor ?? null);
      } else {
        setErrorMsg("Tải video MP4/MOV/WebM hoặc dán URL Reels được hỗ trợ.");
      }
    } catch (err) {
      setItems([]);
      setNextCursor(null);
      setHasMore(false);
      setErrorMsg(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Xử lý video/URL thất bại.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleFindSimilar = (ad: LocalSearchAd) => {
    const queryText = ad.title || ad.page_name || ad.library_id;
    setInputMethod("keyword");
    setKeyword(queryText);
    void executeDiscoveryFetch({
      activeTab: "all",
      cursorVal: null,
      append: false,
      submittedKeyword: queryText,
      useSearchEndpoint: true,
    });
  };

  if (authLoading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-zinc-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải phiên làm việc...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Search Header Card */}
      <section className="rounded-xl border border-zinc-200 bg-white p-5 shadow-xs">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-lg font-semibold tracking-tight text-zinc-950">
              Tìm kiếm & Khám phá ADS Intelligence
            </h1>
            <p className="text-xs text-zinc-500">
              Kho quảng cáo đọc trực tiếp dữ liệu trong Neon • Tìm kiếm từ khóa ưu tiên Neon và bổ sung từ Gateway khi nhấn Tìm kiếm
            </p>
          </div>

          {/* Search Mode Switcher */}
          <div className="inline-flex rounded-lg border border-zinc-200 bg-zinc-100 p-1">
            <button
              type="button"
              onClick={() => setInputMethod("keyword")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                inputMethod === "keyword"
                  ? "bg-white text-zinc-950 shadow-xs"
                  : "text-zinc-600 hover:text-zinc-900"
              }`}
            >
              <Search className="h-3.5 w-3.5" /> Từ khóa
            </button>
            <button
              type="button"
              onClick={() => {
                setInputMethod("image");
                setSelectedFile(null);
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                inputMethod === "image"
                  ? "bg-white text-zinc-950 shadow-xs"
                  : "text-zinc-600 hover:text-zinc-900"
              }`}
            >
              <ImageIcon className="h-3.5 w-3.5" /> Hình ảnh
            </button>
            <button
              type="button"
              onClick={() => {
                setInputMethod("video_url");
                setSelectedFile(null);
              }}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                inputMethod === "video_url"
                  ? "bg-white text-zinc-950 shadow-xs"
                  : "text-zinc-600 hover:text-zinc-900"
              }`}
            >
              <Film className="h-3.5 w-3.5" /> Video / URL
            </button>
          </div>
        </div>

        <form onSubmit={(e) => void handleSearchSubmit(e)} className="mt-4 space-y-4">
          {inputMethod === "keyword" && (
            <div className="flex flex-col gap-2 sm:flex-row">
              <div className="relative flex-1">
                <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
                <input
                  type="text"
                  value={keyword}
                  onChange={(e) => setKeyword(e.target.value)}
                  placeholder="Nhập từ khóa sản phẩm, brand, Fanpage, domain hoặc Library ID (VD: Dép nam, Thịt trâu gác bếp)..."
                  className="w-full rounded-lg border border-zinc-300 bg-white py-2.5 pl-9 pr-3 text-sm text-zinc-950 placeholder:text-zinc-400 focus:border-zinc-900 focus:outline-none"
                />
              </div>
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs font-medium text-zinc-700">
                <input
                  type="checkbox"
                  checked={exactMatch}
                  onChange={(e) => setExactMatch(e.target.checked)}
                  className="accent-zinc-950"
                />
                Khớp chính xác
              </label>
              <button
                type="submit"
                disabled={busy}
                className="inline-flex items-center justify-center gap-2 rounded-lg bg-[#0866FF] px-5 py-2.5 text-sm font-semibold text-white hover:bg-[#0758d6] disabled:opacity-50"
              >
                {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
                Tìm kiếm
              </button>
            </div>
          )}

          {inputMethod === "image" && (
            <div className="flex flex-col gap-3 rounded-lg border border-dashed border-zinc-300 bg-zinc-50 p-4 sm:flex-row sm:items-center sm:justify-between">
              <div className="flex items-center gap-3">
                <Upload className="h-5 w-5 text-zinc-500" />
                <div>
                  <div className="text-xs font-medium text-zinc-900">
                    Tải lên ảnh sản phẩm (JPEG/PNG/WebP tối đa 10 MiB)
                  </div>
                  <div className="text-[11px] text-zinc-500">
                    {selectedFile ? `Đã chọn: ${selectedFile.name}` : "Chưa chọn ảnh nào"}
                  </div>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                  className="text-xs text-zinc-700 file:mr-2 file:rounded-md file:border file:border-zinc-300 file:bg-white file:px-3 file:py-1.5 file:text-xs file:font-medium"
                />
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  Nhận diện & Tìm ADS
                </button>
              </div>
            </div>
          )}

          {inputMethod === "video_url" && (
            <div className="space-y-3 rounded-lg border border-zinc-200 bg-zinc-50 p-4">
              <div className="grid gap-3 md:grid-cols-2">
                <div>
                  <label className="mb-1 block text-xs font-medium text-zinc-700">
                    Dán URL Reels / Video hợp lệ
                  </label>
                  <div className="relative">
                    <Link2 className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-zinc-400" />
                    <input
                      type="url"
                      value={videoUrlInput}
                      onChange={(e) => setVideoUrlInput(e.target.value)}
                      placeholder="https://www.instagram.com/reel/..."
                      className="w-full rounded-lg border border-zinc-300 bg-white py-2 pl-8 pr-3 text-xs text-zinc-900 focus:border-zinc-900 focus:outline-none"
                    />
                  </div>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-medium text-zinc-700">
                    Hoặc tải video local (MP4 / MOV / WebM)
                  </label>
                  <input
                    type="file"
                    accept="video/mp4,video/quicktime,video/webm"
                    onChange={(e) => setSelectedFile(e.target.files?.[0] ?? null)}
                    className="w-full text-xs text-zinc-700 file:mr-2 file:rounded-md file:border file:border-zinc-300 file:bg-white file:px-3 file:py-1.5 file:text-xs file:font-medium"
                  />
                </div>
              </div>
              <div className="flex items-center justify-between">
                <span className="text-[11px] text-zinc-500">
                  Trích xuất tối đa 3–4 frame chính; chỉ hoạt động khi adapter & AI vision được bật.
                </span>
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  Phân tích Video & Tìm
                </button>
              </div>
            </div>
          )}

          {/* Platform Filter Bar — Default All platforms */}
          <div className="flex flex-col gap-2 border-t border-zinc-100 pt-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="mr-1 text-xs font-medium text-zinc-500">Nền tảng:</span>
              <button
                type="button"
                onClick={() => setSelectedPlatforms([])}
                className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                  selectedPlatforms.length === 0
                    ? "border-zinc-950 bg-zinc-950 text-white"
                    : "border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50"
                }`}
              >
                All platforms
              </button>
              {ALL_META_PLATFORMS.map((p) => {
                const active = selectedPlatforms.includes(p.id);
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => togglePlatform(p.id)}
                    className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                      active
                        ? "border-zinc-900 bg-zinc-900 text-white"
                        : "border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50"
                    }`}
                  >
                    {p.label}
                  </button>
                );
              })}
              {selectedPlatforms.length > 1 && (
                <label className="ml-2 inline-flex cursor-pointer items-center gap-1.5 text-[11px] text-zinc-600">
                  <input
                    type="checkbox"
                    checked={matchAllPlatforms}
                    onChange={(e) => setMatchAllPlatforms(e.target.checked)}
                    className="accent-zinc-950"
                  />
                  Khớp tất cả nền tảng đã chọn
                </label>
              )}
            </div>

            <button
              type="button"
              onClick={() => setFiltersOpen((o) => !o)}
              className="inline-flex items-center gap-1.5 self-start rounded-md border border-zinc-200 bg-white px-3 py-1 text-xs font-medium text-zinc-800 hover:bg-zinc-50 sm:self-auto"
            >
              <SlidersHorizontal className="h-3.5 w-3.5" />
              Bộ lọc nâng cao
              {filtersOpen ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
            </button>
          </div>

          {/* Collapsible Advanced Filters */}
          {filtersOpen && (
            <div className="grid gap-3 rounded-lg border border-zinc-200 bg-zinc-50 p-4 sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Quốc gia (ISO2 / ALL)</label>
                <input
                  type="text"
                  maxLength={3}
                  value={country}
                  onChange={(e) => setCountry(e.target.value)}
                  placeholder="VN, US..."
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Loại creative</label>
                <select
                  value={mediaType}
                  onChange={(e) => setMediaType(e.target.value as "all" | "image" | "video")}
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                >
                  <option value="all">Tất cả (Ảnh & Video)</option>
                  <option value="image">Chỉ Ảnh</option>
                  <option value="video">Chỉ Video</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Trạng thái chạy</label>
                <select
                  value={activeStatus}
                  onChange={(e) => setActiveStatus(e.target.value as LocalActiveStatusFilter)}
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                >
                  <option value="all">Tất cả trạng thái</option>
                  <option value="active">Active</option>
                  <option value="paused">Paused</option>
                  <option value="inactive">Inactive</option>
                  <option value="unknown">Unknown</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Tên Fanpage</label>
                <input
                  type="text"
                  value={fanpageName}
                  onChange={(e) => setFanpageName(e.target.value)}
                  placeholder="Tìm theo Fanpage..."
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Domain sản phẩm</label>
                <div className="flex gap-1">
                  <input
                    type="text"
                    value={domainInput}
                    onChange={(e) => setDomainInput(e.target.value)}
                    placeholder="shop.vn"
                    className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                  />
                  <select
                    value={domainMode}
                    onChange={(e) => setDomainMode(e.target.value as "exact" | "fuzzy")}
                    className="rounded border border-zinc-300 bg-white px-1.5 text-xs"
                  >
                    <option value="fuzzy">Gần đúng</option>
                    <option value="exact">Chính xác</option>
                  </select>
                </div>
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">Số ngày chạy tối thiểu</label>
                <input
                  type="number"
                  min={1}
                  value={minRunningDays}
                  onChange={(e) => setMinRunningDays(e.target.value)}
                  placeholder="VD: 7"
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">
                  Burst Index min {!canAdvanced && "(Gói trả phí)"}
                </label>
                <input
                  type="number"
                  min={0}
                  max={100}
                  step={0.1}
                  disabled={!canAdvanced}
                  value={burstMin}
                  onChange={(e) => setBurstMin(e.target.value)}
                  placeholder="0 - 100"
                  className="w-full rounded border border-zinc-300 bg-white px-2.5 py-1.5 text-xs disabled:bg-zinc-100"
                />
              </div>
              <div>
                <label className="mb-1 block text-[11px] font-medium text-zinc-600">
                  Scaling / Creative min {!canAdvanced && "(Gói trả phí)"}
                </label>
                <div className="flex gap-1">
                  <input
                    type="number"
                    min={0}
                    max={100}
                    disabled={!canAdvanced}
                    value={scalingMin}
                    onChange={(e) => setScalingMin(e.target.value)}
                    placeholder="Scale min"
                    className="w-1/2 rounded border border-zinc-300 bg-white px-2 py-1.5 text-xs disabled:bg-zinc-100"
                  />
                  <input
                    type="number"
                    min={0}
                    disabled={!canAdvanced}
                    value={duplicateMin}
                    onChange={(e) => setDuplicateMin(e.target.value)}
                    placeholder="Trùng min"
                    className="w-1/2 rounded border border-zinc-300 bg-white px-2 py-1.5 text-xs disabled:bg-zinc-100"
                  />
                </div>
              </div>
            </div>
          )}
        </form>
      </section>

      {!authenticated && (
        <div className="flex flex-col items-start justify-between gap-3 rounded-xl border border-zinc-300 bg-white p-5 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-sm font-semibold text-zinc-950">Đăng nhập để sử dụng kho dữ liệu ADS Intelligence</h2>
            <p className="text-xs text-zinc-500">
              Hệ thống kiểm soát quyền theo tài khoản và hạn mức gói thuê tháng phía backend.
            </p>
          </div>
          <div className="flex gap-2">
            <Link
              href="/login"
              className="rounded-lg border border-zinc-300 bg-white px-4 py-2 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
            >
              Đăng nhập
            </Link>
            <Link
              href="/register"
              className="rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800"
            >
              Tạo tài khoản
            </Link>
          </div>
        </div>
      )}

      {/* Discovery Tabs + Sort Controls */}
      {authenticated && (
        <>
          <div className="flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex flex-wrap gap-1.5">
              {DISCOVERY_TABS.map((item) => {
                const active = tab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    title={item.hint}
                    onClick={() => {
                      setTab(item.id);
                      setNextCursor(null);
                      void executeDiscoveryFetch({
                        activeTab: item.id,
                        cursorVal: null,
                        append: false,
                      });
                    }}
                    className={`rounded-lg border px-3 py-1.5 text-xs font-medium ${
                      active
                        ? "border-[#0866FF] bg-[#0866FF] text-white"
                        : "border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-100"
                    }`}
                  >
                    {item.label}
                  </button>
                );
              })}
            </div>

            <div className="flex items-center gap-2">
              <select
                value={sortBy}
                onChange={(e) => {
                  const chosen = e.target.value as LocalSortField;
                  setSortBy(chosen);
                  setNextCursor(null);
                  void executeDiscoveryFetch({
                    activeTab: tab,
                    cursorVal: null,
                    append: false,
                    nextSort: chosen,
                  });
                }}
                className="rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-800"
              >
                {SORT_OPTIONS.map((opt) => (
                  <option
                    key={opt.value}
                    value={opt.value}
                    disabled={opt.value === "relevance" && !keyword.trim()}
                  >
                    {opt.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => {
                  const flipped = sortDirection === "desc" ? "asc" : "desc";
                  setSortDirection(flipped);
                  setNextCursor(null);
                  void executeDiscoveryFetch({
                    activeTab: tab,
                    cursorVal: null,
                    append: false,
                    nextDir: flipped,
                  });
                }}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-800 hover:bg-zinc-50"
              >
                <ArrowDownUp className="h-3.5 w-3.5" />
                {sortDirection === "desc" ? "Giảm dần" : "Tăng dần"}
              </button>
            </div>
          </div>

          {/* Scope & Freshness Banner */}
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-xs text-zinc-600">
            <span className="inline-flex items-center gap-2">
              <Database className="h-3.5 w-3.5 shrink-0 text-[#0866FF]" />
              <span className="rounded bg-[#0866FF]/10 px-1.5 py-0.5 text-[10px] font-semibold text-[#0866FF]">
                {dataSourceKind === "local"
                  ? "Kho Neon"
                  : dataSourceKind === "hybrid"
                    ? "Neon + Gateway"
                    : "Gateway -> Neon"}
              </span>
              <span>{scopeNote}</span>
            </span>
            <span className="tabular-nums text-[11px] text-zinc-500">
              {freshnessLabel ? `Quan sát gần nhất: ${freshnessLabel}` : "Kho Neon hiện tại"} •{" "}
              {items.length} quảng cáo đang hiển thị
            </span>
          </div>

          {aiSuggestionNote && (
            <div className="rounded-lg border border-zinc-900 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-white">
              {aiSuggestionNote}
            </div>
          )}

          {errorMsg && (
            <div className="flex items-center gap-2 rounded-lg border border-zinc-300 bg-zinc-100 px-3.5 py-2.5 text-xs font-medium text-zinc-900">
              <AlertCircle className="h-4 w-4 shrink-0 text-zinc-700" />
              <span>{errorMsg}</span>
            </div>
          )}

          {/* Responsive Grid */}
          {items.length > 0 ? (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
              {items.map((ad) => (
                <AdCard
                  key={`${ad.platform}:${ad.library_id}`}
                  ad={ad}
                  onFindSimilar={handleFindSimilar}
                />
              ))}
            </div>
          ) : (
            !busy && (
              <div className="rounded-xl border border-zinc-200 bg-white p-10 text-center">
                <Database className="mx-auto h-8 w-8 text-zinc-300" />
                <div className="mt-2 text-sm font-medium text-zinc-900">
                  Không có quảng cáo phù hợp trong phạm vi kho nội bộ hiện tại
                </div>
                <p className="mt-1 text-xs text-zinc-500">
                  Thử nới lỏng bộ lọc, chọn All platforms hoặc chuyển tab Tất cả ADS.
                </p>
              </div>
            )
          )}

          {hasMore && nextCursor && (
            <div className="flex justify-center pt-2">
              <button
                type="button"
                disabled={busy}
                onClick={() =>
                  void executeDiscoveryFetch({
                    activeTab: tab,
                    cursorVal: nextCursor,
                    append: true,
                    useSearchEndpoint: Boolean(keyword.trim()),
                  })
                }
                className="inline-flex items-center gap-2 rounded-lg border border-zinc-300 bg-white px-5 py-2 text-xs font-medium text-zinc-900 hover:bg-zinc-50 disabled:opacity-50"
              >
                {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                Tải thêm quảng cáo
              </button>
            </div>
          )}
        </>
      )}
    </div>
  );
}

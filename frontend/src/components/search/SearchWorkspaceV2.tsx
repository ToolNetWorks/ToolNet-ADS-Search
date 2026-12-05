"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import {
  appendRecentlySeenIds,
  createDiscoverySeed,
  mergeUniqueAds,
  readRecentlySeenIds,
} from "@/lib/discoveryFeedState";
import type {
  DiscoveryTab,
  LocalActiveStatusFilter,
  LocalSearchAd,
  LocalSortDirection,
  LocalSortField,
  MetaPlatformId,
} from "@/types/api";

import { SearchFilters } from "./SearchFilters";
import { SearchModeTabs } from "./SearchModeTabs";
import { SearchSummary } from "./SearchSummary";
import { SearchModeSwitcher } from "./SearchModeSwitcher";
import { MediaInput } from "./MediaInput";
import { SearchResults } from "./SearchResults";

type InputMethod = "keyword" | "image" | "video_url";
type WorkspaceViewMode = "discovery" | "search";

interface ActiveFilter {
  key: string;
  label: string;
  value: string;
  onRemove: () => void;
}

export function SearchWorkspaceV2() {
  const { authenticated, loading: authLoading, subscription, refreshWorkspace } = useAuth();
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

  // Results & Discovery session state
  const [viewMode, setViewMode] = useState<WorkspaceViewMode>("discovery");
  const [tab, setTab] = useState<DiscoveryTab>("all");
  const [sortBy, setSortBy] = useState<LocalSortField>("relevance");
  const [sortDirection, setSortDirection] = useState<LocalSortDirection>("desc");
  const [items, setItems] = useState<LocalSearchAd[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [freshnessLabel, setFreshnessLabel] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const sessionSeedRef = useRef<string>(createDiscoverySeed());
  const excludeSnapshotRef = useRef<string[]>([]);
  const submissionKey = useRef<string | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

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

  const executeWorkspaceFetch = useCallback(
    async ({
      mode,
      activeTab,
      cursorVal = null,
      append = false,
      submittedKeyword = keyword.trim() || null,
      nextSort = sortBy,
      nextDir = sortDirection,
      nextMediaType = mediaType,
      nextSeed,
      rememberCurrentIds = false,
    }: {
      mode: WorkspaceViewMode;
      activeTab: DiscoveryTab;
      cursorVal?: string | null;
      append?: boolean;
      submittedKeyword?: string | null;
      nextSort?: LocalSortField;
      nextDir?: LocalSortDirection;
      nextMediaType?: "all" | "image" | "video";
      nextSeed?: string;
      rememberCurrentIds?: boolean;
    }) => {
      if (!authenticated) return;
      if (append) {
        setLoadingMore(true);
      } else {
        setBusy(true);
      }
      setErrorMsg(null);
      try {
        const filters = {
          ...buildFiltersPayload(),
          media_type: nextMediaType,
        };

        if (mode === "search") {
          const resolvedSort =
            nextSort === "relevance" && !submittedKeyword ? "last_seen_at" : nextSort;
          if (!append || !submissionKey.current) submissionKey.current = crypto.randomUUID();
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
          }, submissionKey.current);
          if (!append) void refreshWorkspace();
          const upstreamStatus = "upstream_status" in res ? String(res.upstream_status) : "";
          if (res.returned_count === 0 && upstreamStatus === "skipped_budget_exhausted") {
            setErrorMsg(subscription?.plan.daily_upstream_refresh_limit === 0
              ? "Gói hiện tại có 0 lượt tìm dữ liệu mới mỗi ngày."
              : "Còn 0 lượt tìm dữ liệu mới. Hạn mức được cấp lại lúc 07:00 hằng ngày (giờ Việt Nam).");
          } else if (res.returned_count === 0 && (upstreamStatus.startsWith("failed_") || upstreamStatus === "skipped_daily_gateway_budget")) {
            setErrorMsg("Dịch vụ tìm kiếm dữ liệu mới đang tạm gián đoạn.");
          }
          setViewMode("search");
          setItems((prev) => (append ? mergeUniqueAds(prev, res.items) : res.items));
          setNextCursor(res.next_cursor);
          setHasMore(res.has_more);
          setFreshnessLabel(
            res.last_observed_at ? res.last_observed_at : null,
          );

          if (!append && submittedKeyword) {
            void customerApi
              .recordHistory({
                search_type: "keyword",
                keyword: submittedKeyword,
                publisher_platforms: selectedPlatforms,
                country: filters.country ?? undefined,
                mode: exactMatch ? "exact" : "keyword",
                returned_count: res.returned_count,
                status: upstreamStatus.startsWith("failed_") ? "failed" : res.returned_count > 0 ? "completed" : "empty",
                replay_query: {
                  provider: "auto",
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
          if (!append) {
            const seedVal = nextSeed ?? createDiscoverySeed();
            sessionSeedRef.current = seedVal;
            const currentSeen = readRecentlySeenIds();
            excludeSnapshotRef.current = rememberCurrentIds
              ? appendRecentlySeenIds(
                  currentSeen,
                  items.map((ad) => ad.library_id),
                )
              : currentSeen;
          }

          const feed = await customerApi.getDiscoveryFeed({
            tab: activeTab,
            filters,
            seed: sessionSeedRef.current,
            exclude_library_ids: excludeSnapshotRef.current,
            cursor: cursorVal,
          });
          sessionSeedRef.current = feed.seed;
          setViewMode("discovery");
          setItems((prev) => (append ? mergeUniqueAds(prev, feed.items) : feed.items));
          setNextCursor(feed.next_cursor);
          setHasMore(feed.has_more);
          setFreshnessLabel(
            feed.last_observed_at ? feed.last_observed_at : null,
          );
        }
      } catch (err) {
        if (!append) {
          setItems([]);
          setNextCursor(null);
          setHasMore(false);
        }
        if (err instanceof ApiClientError) {
          setErrorMsg(err.code === "SEARCH_QUOTA_EXCEEDED"
            ? err.message
            : "Không thể tải dữ liệu quảng cáo lúc này. Vui lòng thử lại.");
        } else {
          setErrorMsg("Không thể tải dữ liệu quảng cáo lúc này.");
        }
      } finally {
        if (append) {
          setLoadingMore(false);
        } else {
          setBusy(false);
        }
      }
    },
    [
      authenticated,
      subscription,
      refreshWorkspace,
      buildFiltersPayload,
      exactMatch,
      items,
      keyword,
      mediaType,
      selectedPlatforms,
      sortBy,
      sortDirection,
    ],
  );

  useEffect(() => {
    if (authenticated) {
      void executeWorkspaceFetch({
        mode: "discovery",
        activeTab: "all",
        nextSeed: createDiscoverySeed(),
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  useEffect(() => {
    const node = sentinelRef.current;
    if (
      !node ||
      !hasMore ||
      !nextCursor ||
      busy ||
      loadingMore ||
      typeof IntersectionObserver === "undefined"
    ) {
      return;
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries[0]?.isIntersecting) return;
        void executeWorkspaceFetch({
          mode: viewMode,
          activeTab: tab,
          cursorVal: nextCursor,
          append: true,
        });
      },
      { rootMargin: "280px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [busy, executeWorkspaceFetch, hasMore, loadingMore, nextCursor, tab, viewMode]);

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
      setErrorMsg("Vui lòng đăng nhập để tìm kiếm quảng cáo.");
      return;
    }
    setAiSuggestionNote(null);

    if (inputMethod === "keyword") {
      const cleanedKw = keyword.trim();
      const hasTargetedFilter = Boolean(
        cleanedKw || fanpageName.trim() || domainInput.trim(),
      );
      if (hasTargetedFilter) {
        await executeWorkspaceFetch({
          mode: "search",
          activeTab: tab,
          cursorVal: null,
          append: false,
          submittedKeyword: cleanedKw || null,
        });
      } else {
        await executeWorkspaceFetch({
          mode: "discovery",
          activeTab: tab,
          cursorVal: null,
          append: false,
          submittedKeyword: null,
          nextSeed: createDiscoverySeed(),
          rememberCurrentIds: true,
        });
      }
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
        setViewMode("search");
        if (primary) setKeyword(primary);
        setItems(res.local_search?.items ?? []);
        setHasMore(res.local_search?.has_more ?? false);
        setNextCursor(res.local_search?.next_cursor ?? null);
      } catch (err) {
        setItems([]);
        setNextCursor(null);
        setHasMore(false);
        setErrorMsg(
          err instanceof ApiClientError ? err.message : "Nhận diện ảnh thất bại.",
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
        setViewMode("search");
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
        const primary = res.recognition.keywords.primary_keyword;
        setViewMode("search");
        if (primary) setKeyword(primary);
        setAiSuggestionNote(
          primary
            ? `Nhận diện video: "${primary}"`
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
        err instanceof ApiClientError ? err.message : "Xử lý video/URL thất bại.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleFindSimilar = (ad: LocalSearchAd) => {
    const queryText = ad.title || ad.page_name || ad.library_id;
    setInputMethod("keyword");
    setKeyword(queryText);
    void executeWorkspaceFetch({
      mode: "search",
      activeTab: "all",
      cursorVal: null,
      append: false,
      submittedKeyword: queryText,
    });
  };

  const handleRefreshDiscovery = useCallback(() => {
    setKeyword("");
    setFanpageName("");
    setDomainInput("");
    setAiSuggestionNote(null);
    void executeWorkspaceFetch({
      mode: "discovery",
      activeTab: tab,
      cursorVal: null,
      append: false,
      submittedKeyword: null,
      nextSeed: createDiscoverySeed(),
      rememberCurrentIds: true,
    });
  }, [tab, executeWorkspaceFetch]);

  const handleLoadMore = () => {
    void executeWorkspaceFetch({
      mode: viewMode,
      activeTab: tab,
      cursorVal: nextCursor,
      append: true,
    });
  };

  const handleRetry = () => {
    void executeWorkspaceFetch({
      mode: viewMode,
      activeTab: tab,
      cursorVal: null,
      append: false,
      submittedKeyword: viewMode === "search" ? keyword.trim() || null : null,
      nextSeed: viewMode === "discovery" ? createDiscoverySeed() : undefined,
      rememberCurrentIds: viewMode === "discovery",
    });
  };

  const [shouldRefreshDiscovery, setShouldRefreshDiscovery] = useState(false);

  useEffect(() => {
    if (shouldRefreshDiscovery) {
      setShouldRefreshDiscovery(false);
      handleRefreshDiscovery();
    }
  }, [shouldRefreshDiscovery, handleRefreshDiscovery]);

  const handleClearKeywordFilter = useCallback(() => {
    setKeyword("");
    setShouldRefreshDiscovery(true);
  }, []);

  // Build active filters for display
  const activeFilters: ActiveFilter[] = React.useMemo(() => {
    const filters: ActiveFilter[] = [];
    if (keyword.trim()) {
      filters.push({
        key: "keyword",
        label: `Từ khóa: "${keyword.trim()}"`,
        value: keyword.trim(),
        onRemove: handleClearKeywordFilter,
      });
    }
    if (exactMatch) {
      filters.push({
        key: "exactMatch",
        label: "Khớp chính xác",
        value: "true",
        onRemove: () => setExactMatch(false),
      });
    }
    if (selectedPlatforms.length > 0) {
      filters.push({
        key: "platforms",
        label: `Nền tảng: ${selectedPlatforms.join(", ")}`,
        value: selectedPlatforms.join(","),
        onRemove: () => setSelectedPlatforms([]),
      });
    }
    if (matchAllPlatforms) {
      filters.push({
        key: "matchAllPlatforms",
        label: "Khớp tất cả nền tảng",
        value: "true",
        onRemove: () => setMatchAllPlatforms(false),
      });
    }
    if (country.trim()) {
      filters.push({
        key: "country",
        label: `Quốc gia: ${country.trim().toUpperCase()}`,
        value: country.trim().toUpperCase(),
        onRemove: () => setCountry(""),
      });
    }
    if (mediaType !== "all") {
      filters.push({
        key: "mediaType",
        label: `Loại: ${mediaType === "image" ? "Ảnh" : "Video"}`,
        value: mediaType,
        onRemove: () => setMediaType("all"),
      });
    }
    if (activeStatus !== "all") {
      filters.push({
        key: "activeStatus",
        label: `Trạng thái: ${activeStatus === "active" ? "Đang chạy" : "Đã dừng"}`,
        value: activeStatus,
        onRemove: () => setActiveStatus("all"),
      });
    }
    if (fanpageName.trim()) {
      filters.push({
        key: "fanpageName",
        label: `Fanpage: ${fanpageName.trim()}`,
        value: fanpageName.trim(),
        onRemove: () => setFanpageName(""),
      });
    }
    if (domainInput.trim()) {
      filters.push({
        key: "domainInput",
        label: `Domain: ${domainInput.trim()} (${domainMode})`,
        value: domainInput.trim(),
        onRemove: () => setDomainInput(""),
      });
    }
    if (minRunningDays) {
      filters.push({
        key: "minRunningDays",
        label: `Ngày chạy ≥ ${minRunningDays}`,
        value: minRunningDays,
        onRemove: () => setMinRunningDays(""),
      });
    }
    if (burstMin) {
      filters.push({
        key: "burstMin",
        label: `Burst ≥ ${burstMin}`,
        value: burstMin,
        onRemove: () => setBurstMin(""),
      });
    }
    if (scalingMin) {
      filters.push({
        key: "scalingMin",
        label: `Scale ≥ ${scalingMin}`,
        value: scalingMin,
        onRemove: () => setScalingMin(""),
      });
    }
    if (duplicateMin) {
      filters.push({
        key: "duplicateMin",
        label: `Trùng ≥ ${duplicateMin}`,
        value: duplicateMin,
        onRemove: () => setDuplicateMin(""),
      });
    }
    return filters;
  }, [
    keyword,
    exactMatch,
    selectedPlatforms,
    matchAllPlatforms,
    country,
    mediaType,
    activeStatus,
    fanpageName,
    domainInput,
    domainMode,
    minRunningDays,
    burstMin,
    scalingMin,
    duplicateMin,
    handleClearKeywordFilter,
  ]);

  const clearAllFilters = () => {
    setKeyword("");
    setExactMatch(false);
    setSelectedPlatforms([]);
    setMatchAllPlatforms(false);
    setCountry("");
    setMediaType("all");
    setActiveStatus("all");
    setFanpageName("");
    setDomainInput("");
    setDomainMode("fuzzy");
    setMinRunningDays("");
    setBurstMin("");
    setScalingMin("");
    setDuplicateMin("");
    handleRefreshDiscovery();
  };

  if (authLoading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-[var(--color-text-tertiary)]">
        <svg
          className="mr-2 h-4 w-4 animate-spin text-[var(--color-primary)]"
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
        Đang tải phiên làm việc...
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Search Header Card */}
      <section className="rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="flex items-center gap-2 text-lg font-semibold tracking-tight text-[var(--color-text-primary)]">
              <svg
                className="h-5 w-5 text-[var(--color-primary)]"
                fill="none"
                stroke="currentColor"
                viewBox="0 0 24 24"
                aria-hidden="true"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"
                />
                <path d="M20 3v4" />
                <path d="M22 5h-4" />
                <path d="M4 17v2" />
                <path d="M5 18H3" />
              </svg>
              {viewMode === "discovery" ? "Khám phá quảng cáo" : "Tìm kiếm quảng cáo"}
            </h1>
            <p className="text-xs text-[var(--color-text-tertiary)]">
              {viewMode === "discovery"
                ? "Nhấn Làm mới để xem nhóm quảng cáo khác."
                : "Quảng cáo phù hợp với từ khóa và bộ lọc bạn đã chọn."}
            </p>
          </div>

          <SearchModeSwitcher
            inputMethod={inputMethod}
            onMethodChange={(method) => {
              setInputMethod(method);
              if (method === "image" || method === "video_url") {
                setSelectedFile(null);
              }
            }}
          />
        </div>

        <MediaInput
          inputMethod={inputMethod}
          selectedFile={selectedFile}
          onFileChange={setSelectedFile}
          videoUrlInput={videoUrlInput}
          onVideoUrlChange={setVideoUrlInput}
          busy={busy}
          onSubmit={handleSearchSubmit}
          onClearFile={() => setSelectedFile(null)}
        />

        <SearchFilters
          keyword={keyword}
          onKeywordChange={setKeyword}
          exactMatch={exactMatch}
          onExactMatchChange={setExactMatch}
          onClearKeyword={() => {
            setKeyword("");
            handleRefreshDiscovery();
          }}
          selectedPlatforms={selectedPlatforms}
          onTogglePlatform={togglePlatform}
          matchAllPlatforms={matchAllPlatforms}
          onMatchAllPlatformsChange={setMatchAllPlatforms}
          onClearPlatforms={() => setSelectedPlatforms([])}
          filtersOpen={filtersOpen}
          onFiltersOpenChange={setFiltersOpen}
          country={country}
          onCountryChange={setCountry}
          mediaType={mediaType}
          onMediaTypeChange={setMediaType}
          activeStatus={activeStatus}
          onActiveStatusChange={setActiveStatus}
          fanpageName={fanpageName}
          onFanpageNameChange={setFanpageName}
          domainInput={domainInput}
          onDomainInputChange={setDomainInput}
          domainMode={domainMode}
          onDomainModeChange={setDomainMode}
          minRunningDays={minRunningDays}
          onMinRunningDaysChange={setMinRunningDays}
          burstMin={burstMin}
          onBurstMinChange={setBurstMin}
          scalingMin={scalingMin}
          onScalingMinChange={setScalingMin}
          duplicateMin={duplicateMin}
          onDuplicateMinChange={setDuplicateMin}
          canAdvanced={canAdvanced}
          activeFilters={activeFilters}
          onClearAllFilters={clearAllFilters}
          busy={busy}
          loadingMore={loadingMore}
          onSearch={handleSearchSubmit}
          onRefresh={handleRefreshDiscovery}
        />
      </section>

      {!authenticated && (
        <div className="flex flex-col items-start justify-between gap-3 rounded-xl border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] p-5 sm:flex-row sm:items-center">
          <div>
            <h2 className="text-sm font-semibold text-[var(--color-text-primary)]">Đăng nhập để tìm kiếm quảng cáo</h2>
            <p className="text-xs text-[var(--color-text-tertiary)]">
              Xem tính năng và hạn mức trong gói dịch vụ của bạn.
            </p>
          </div>
          <div className="flex gap-2">
            <a
              href="/login"
              className="rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-4 py-2 text-xs font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-neutral-50)]"
            >
              Đăng nhập
            </a>
            <a
              href="/register"
              className="rounded-lg bg-[var(--color-primary)] px-4 py-2 text-xs font-medium text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]"
            >
              Tạo tài khoản
            </a>
          </div>
        </div>
      )}

      {authenticated && (
        <>
          <SearchModeTabs
            viewMode={viewMode}
            tab={tab}
            onTabChange={(newTab) => {
              setTab(newTab);
              setNextCursor(null);
              void executeWorkspaceFetch({
                mode: viewMode,
                activeTab: newTab,
                cursorVal: null,
                append: false,
                nextSeed: createDiscoverySeed(),
              });
            }}
            mediaType={mediaType}
            onMediaTypeChange={(type) => {
              setMediaType(type);
              setNextCursor(null);
              void executeWorkspaceFetch({
                mode: viewMode,
                activeTab: tab,
                cursorVal: null,
                append: false,
                nextMediaType: type,
                nextSeed: createDiscoverySeed(),
              });
            }}
            busy={busy}
            onRefresh={handleRefreshDiscovery}
            keyword={keyword}
            sortBy={sortBy}
            sortDirection={sortDirection}
            onSortChange={setSortBy}
            onSortDirectionChange={setSortDirection}
            onBackToDiscovery={handleRefreshDiscovery}
            canUseRelevanceSort={keyword.trim().length > 0}
          />

          <SearchSummary
            viewMode={viewMode}
            freshnessLabel={freshnessLabel ? formatShortDate(freshnessLabel) : null}
            itemCount={items.length}
            aiSuggestionNote={aiSuggestionNote}
            errorMsg={errorMsg}
          />

          <SearchResults
            items={items}
            busy={busy}
            loadingMore={loadingMore}
            hasMore={hasMore}
            nextCursor={nextCursor}
            errorMsg={errorMsg}
            onFindSimilar={handleFindSimilar}
            onLoadMore={handleLoadMore}
            onRetry={handleRetry}
            onRefresh={handleRefreshDiscovery}
          />
        </>
      )}
    </div>
  );
}

function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "Chưa rõ";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Chưa rõ";
  return d.toLocaleDateString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}
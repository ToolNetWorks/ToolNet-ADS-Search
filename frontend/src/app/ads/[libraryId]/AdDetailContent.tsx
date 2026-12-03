"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  Activity,
  AlertTriangle,
  ArrowLeft,
  Bookmark,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  Info,
  Layers,
  Loader2,
  MousePointerClick,
  MessageCircle,
  Play,
  RefreshCw,
  TrendingUp,
  Users,
  Wallet,
  Zap,
} from "lucide-react";
import { ApiClientError, customerApi } from "@/lib/api";
import { safeInternalPath } from "@/context/AuthContext";
import {
  formatAnalyticsMetric,
  formatNumeric,
  formatShortDate,
  safeExternalHref,
  translateMissingReasons,
} from "@/lib/format";
import { PlatformBadgeList } from "@/components/ads/PlatformBadge";
import { AdCard } from "@/components/ads/AdCard";
import { AudienceTargeting, AudienceDelivery, AdvertiserTransparency } from "@/components/ads/AudienceIntelligence";
import { CreativeVariants } from "@/components/ads/CreativeVariants";
import type {
  AdDownloadCapabilities,
  AdvertisementHistory,
  AnalyticsMetric,
  LocalSearchAd,
  RelatedAdsPage,
} from "@/types/api";

type DetailErrorAction = "login" | "retry";

interface DetailErrorState {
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

function describeDetailError(error: unknown): DetailErrorState {
  if (!(error instanceof ApiClientError)) {
    return {
      title: "Không thể tải chi tiết quảng cáo",
      description: "Đã xảy ra lỗi không xác định. Vui lòng thử lại.",
      action: "retry",
    };
  }

  if (error.kind === "session" || error.status === 401) {
    return {
      title: "Phiên đăng nhập đã hết hạn",
      description: "Vui lòng đăng nhập lại để xem chi tiết quảng cáo này.",
      code: error.code,
      action: "login",
    };
  }

  if (error.kind === "timeout" || error.code === "REQUEST_TIMEOUT") {
    return {
      title: "Hết thời gian kết nối",
      description:
        "Máy chủ phản hồi quá lâu. Kết nối có thể chậm hoặc tác vụ bổ sung dữ liệu đang mất nhiều thời gian.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.kind === "network") {
    return {
      title: "Không thể kết nối dịch vụ",
      description: "Kết nối mạng bị gián đoạn. Vui lòng kiểm tra mạng và thử lại.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 403) {
    return {
      title: "Không có quyền xem quảng cáo",
      description:
        "Tài khoản hiện tại không được phép truy cập quảng cáo này. Liên hệ quản trị viên workspace nếu cần cấp quyền.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 404) {
    return {
      title: "Quảng cáo không tồn tại",
      description:
        "Không tìm thấy quảng cáo với Library ID này trong kho dữ liệu. Kiểm tra lại đường dẫn hoặc quay về thư viện.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status === 429) {
    return {
      title: "Đã hết hạn mức sử dụng",
      description:
        "Workspace đã dùng hết hạn mức hiện tại. Vui lòng thử lại sau hoặc nâng cấp gói dịch vụ.",
      code: error.code,
      action: "retry",
    };
  }

  if (error.status >= 500) {
    return {
      title: "Dịch vụ tạm thời không khả dụng",
      description:
        "Máy chủ đang gặp sự cố tạm thời. Dữ liệu quảng cáo chưa bị coi là không tồn tại.",
      code: error.code,
      action: "retry",
    };
  }

  return {
    title: "Không thể tải chi tiết quảng cáo",
    description: error.message,
    code: error.code,
    action: "retry",
  };
}

function MetricRow({ label, metric }: { label: string; metric: AnalyticsMetric }) {
  const unavailableReason =
    metric.status !== "AVAILABLE"
      ? translateMissingReasons(metric.reason_codes, "Chưa đủ dữ liệu nguồn hoặc benchmark")
      : null;
  const classificationLabel =
    metric.classification === "TOOLNET_ESTIMATED"
      ? "Ước tính ToolNet"
      : metric.classification === "SOURCE_REPORTED"
        ? "Từ nguồn"
        : metric.classification === "SOURCE_ESTIMATED"
          ? "Ước tính nguồn"
          : metric.classification === "SIMULATED_BUDGET"
            ? "Giả lập ngân sách"
            : "Chưa đủ dữ liệu";
  return (
    <div className="flex flex-col gap-1 border-b border-zinc-100 py-2.5 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <div className="text-xs font-medium text-zinc-900">{label}</div>
        <div className="text-[11px] text-zinc-500">
          {classificationLabel}
          {metric.methodology ? ` • ${metric.methodology}` : ""}
          {unavailableReason ? ` • Lý do: ${unavailableReason}` : ""}
        </div>
      </div>
      <div className="text-right">
        <div className="text-xs font-semibold text-zinc-950 tabular-nums">
          {formatAnalyticsMetric(metric)}
        </div>
        {metric.scenarios && (
          <div className="text-[11px] text-zinc-500 tabular-nums">
            Low {formatNumeric(metric.scenarios.low)} / Base{" "}
            {formatNumeric(metric.scenarios.base)} / High{" "}
            {formatNumeric(metric.scenarios.high)}
          </div>
        )}
      </div>
    </div>
  );
}

function SnapshotTrendChart({
  snapshots,
  metricMode,
}: {
  snapshots: AdvertisementHistory["snapshots"];
  metricMode: "impressions" | "creatives";
}) {
  const numericPoints = snapshots
    .map((pt) => ({
      date: formatShortDate(pt.snapshot_date),
      value:
        metricMode === "impressions"
          ? pt.impressions_max ?? pt.impressions_min
          : pt.creative_count,
    }))
    .filter((item): item is { date: string; value: number } => item.value !== null);

  if (numericPoints.length < 2) {
    return (
      <div className="flex h-44 items-center justify-center rounded-lg border border-zinc-100 bg-zinc-50 text-xs text-zinc-500">
        Chưa đủ mốc snapshot quan sát hợp lệ để vẽ biểu đồ xu hướng (cần tối thiểu 2 ngày snapshot).
      </div>
    );
  }

  const width = 640;
  const height = 180;
  const padX = 36;
  const padY = 20;
  const maxVal = Math.max(...numericPoints.map((p) => p.value), 1);
  const coords = numericPoints.map((p, idx) => {
    const x =
      padX + (idx / Math.max(numericPoints.length - 1, 1)) * (width - padX * 2);
    const y = height - padY - (p.value / maxVal) * (height - padY * 2);
    return { ...p, x, y };
  });
  const pathD = coords
    .map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
    .join(" ");
  const areaD = `${pathD} L ${coords[coords.length - 1].x.toFixed(1)} ${(height - padY).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(height - padY).toFixed(1)} Z`;

  return (
    <div className="w-full overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} className="h-48 w-full min-w-[420px]">
        {[0, 0.25, 0.5, 0.75, 1].map((ratio) => {
          const y = height - padY - ratio * (height - padY * 2);
          return (
            <g key={ratio}>
              <line x1={padX} y1={y} x2={width - padX} y2={y} stroke="#e3e8ef" strokeDasharray="2 3" />
              <text x={padX - 6} y={y + 3} textAnchor="end" fontSize="9" fill="#71717a">
                {formatNumeric(Math.round(maxVal * ratio))}
              </text>
            </g>
          );
        })}
        <path d={areaD} fill={metricMode === "impressions" ? "#dbeafe" : "#dcfce7"} />
        <path
          d={pathD}
          fill="none"
          stroke={metricMode === "impressions" ? "#0866ff" : "#16a34a"}
          strokeWidth="2.5"
          strokeLinejoin="round"
        />
        {coords.map((pt, idx) => (
          <g key={`${pt.date}-${idx}`}>
            <circle
              cx={pt.x}
              cy={pt.y}
              r="3.5"
              fill="#ffffff"
              stroke={metricMode === "impressions" ? "#0866ff" : "#16a34a"}
              strokeWidth="1.75"
            />
            {(idx === 0 || idx === coords.length - 1 || idx % Math.ceil(coords.length / 5) === 0) && (
              <text x={pt.x} y={height - 4} textAnchor="middle" fontSize="9" fill="#71717a">
                {pt.date}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );
}

export function AdDetailContent() {
  const params = useParams<{ libraryId: string }>();
  const searchParams = useSearchParams();
  const libraryId = decodeURIComponent(params.libraryId);
  const platform = searchParams.get("platform") ?? "meta";

  const [ad, setAd] = useState<LocalSearchAd | null>(null);
  const [caps, setCaps] = useState<AdDownloadCapabilities | null>(null);
  const [history, setHistory] = useState<AdvertisementHistory | null>(null);
  const [relatedMode, setRelatedMode] = useState<"fanpage" | "domain" | "creative_group">("fanpage");
  const [relatedAds, setRelatedAds] = useState<RelatedAdsPage["items"]>([]);
  const [relatedBusy, setRelatedBusy] = useState(false);
  const [relatedNote, setRelatedNote] = useState<string | null>(null);
  const [relatedReloadKey, setRelatedReloadKey] = useState(0);
  const [historyWindow, setHistoryWindow] = useState<"5d" | "7d" | "14d" | "30d">("30d");
  const [chartMetric, setChartMetric] = useState<"impressions" | "creatives">("impressions");
  const [selectedCreativeIdx, setSelectedCreativeIdx] = useState(0);
  const [playingVideo, setPlayingVideo] = useState(false);
  const [analyticsOpen, setAnalyticsOpen] = useState(false);
  const [loading, setLoading] = useState(true);
  const [detailError, setDetailError] = useState<DetailErrorState | null>(null);
  const [retryNonce, setRetryNonce] = useState(0);
  const [dlMessage, setDlMessage] = useState<string | null>(null);
  const [enrichBusy, setEnrichBusy] = useState(false);
  const [enrichNote, setEnrichNote] = useState<string | null>(null);
  const [mediaLoadError, setMediaLoadError] = useState(false);
  const [copied, setCopied] = useState(false);
  const [savedNotice, setSavedNotice] = useState(false);
  const detailReady = ad !== null && ad.library_id === libraryId;

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setDetailError(null);
      try {
        const detail = await customerApi.getAdDetail(libraryId, platform);
        if (!active) return;
        setAd(detail);
        setLoading(false);
        const capRes = await customerApi
          .inspectAdDownloads(detail.library_id, detail.platform)
          .catch(() => null);
        if (active) setCaps(capRes);

        if (detail.advertisement_id) {
          const histRes = await customerApi
            .getAdHistory(detail.advertisement_id, historyWindow)
            .catch(() => null);
          if (active) setHistory(histRes);
        }
      } catch (err) {
        if (!active) return;
        setDetailError(describeDetailError(err));
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [libraryId, platform, historyWindow, retryNonce]);

  useEffect(() => {
    if (!ad) return;
    let active = true;
    async function loadRelated() {
      if (!ad) return;
      setRelatedNote(null);
      if (relatedMode === "fanpage" && !ad.page_id) {
        setRelatedAds([]);
        setRelatedNote("Quảng cáo chưa có Page ID để tìm cùng Fanpage.");
        return;
      }
      if (relatedMode === "domain" && !ad.verified_domains.length) {
        setRelatedAds([]);
        setRelatedNote("Chưa có landing domain đã xác minh để tìm quảng cáo cùng Domain.");
        return;
      }
      if (relatedMode === "creative_group" && !ad.creative_group_id) {
        setRelatedAds([]);
        setRelatedNote("Chưa có nhóm creative đã được so sánh trong kho ADS.");
        return;
      }
      try {
        const res = await customerApi.getRelatedAds({
          by: relatedMode,
          page_id: relatedMode === "fanpage" ? ad.page_id : undefined,
          domain: relatedMode === "domain" ? ad.verified_domains[0] : undefined,
          creative_group_id:
            relatedMode === "creative_group" ? ad.creative_group_id : undefined,
          exclude_advertisement_id: ad.advertisement_id ?? undefined,
        });
        if (active) setRelatedAds(res.items);
      } catch {
        if (active) setRelatedAds([]);
      }
    }
    void loadRelated();
    return () => {
      active = false;
    };
  }, [ad, relatedMode, relatedReloadKey]);

  useEffect(() => {
    setMediaLoadError(false);
  }, [ad?.library_id, selectedCreativeIdx]);

  useEffect(() => {
    if (!detailReady) return;
    let active = true;
    setEnrichBusy(true);
    void customerApi.enrichAdDetail(libraryId, platform, "auto").then((response) => {
      if (!active) return;
      setAd(response.ad);
      setEnrichNote(response.message);
    }).catch((error: unknown) => {
      if (active) setEnrichNote(error instanceof ApiClientError ? error.message : "Chưa thể bổ sung chi tiết; đang hiển thị dữ liệu đã lưu.");
    }).finally(() => {
      if (active) setEnrichBusy(false);
    });
    return () => { active = false; };
  }, [libraryId, platform, detailReady]);

  const handleEnrichFromGateway = async () => {
    if (!ad || enrichBusy) return;
    setEnrichBusy(true);
    setEnrichNote("Đang truy vấn bổ sung từ Gateway...");
    try {
      const res = await customerApi.enrichAdDetail(ad.library_id, ad.platform, "auto");
      setAd(res.ad);
      setRelatedReloadKey((value) => value + 1);
      setEnrichNote(res.message);
      const capRes = await customerApi
        .inspectAdDownloads(res.ad.library_id, res.ad.platform)
        .catch(() => null);
      if (capRes) setCaps(capRes);
    } catch (err) {
      setEnrichNote(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể làm mới từ Gateway.",
      );
    } finally {
      setEnrichBusy(false);
    }
  };

  const loadRelatedFromGateway = async () => {
    if (!ad || relatedBusy) return;
    const filters =
      relatedMode === "fanpage" && ad.page_id
        ? { page_id: ad.page_id }
        : relatedMode === "domain" && ad.verified_domains[0]
          ? { domain: ad.verified_domains[0] }
          : ad.page_id
            ? { page_id: ad.page_id }
            : ad.verified_domains[0]
              ? { domain: ad.verified_domains[0] }
              : null;
    if (!filters) {
      setRelatedNote("Chưa có Page ID hoặc domain để tải thêm dữ liệu.");
      return;
    }
    setRelatedBusy(true);
    setRelatedNote("Đang tải thêm dữ liệu liên quan qua Gateway...");
    try {
      const response = await customerApi.searchAds({
        keyword: null,
        filters,
        page_size: 25,
      });
      setRelatedNote(
        response.upstream_attempted
          ? "Đã tải thêm dữ liệu vào kho ADS dùng chung."
          : "Gateway không được gọi; hiển thị dữ liệu Neon hiện có.",
      );
      setRelatedReloadKey((value) => value + 1);
    } catch (err) {
      setRelatedNote(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Không thể tải thêm quảng cáo liên quan.",
      );
    } finally {
      setRelatedBusy(false);
    }
  };

  const triggerDownload = async (assetKind: "video" | "image" | "thumbnail", idx: number) => {
    if (!ad) return;
    setDlMessage("Đang xác thực quyền tải...");
    try {
      const res = await customerApi.resolveAdDownload({
        platform: ad.platform,
        library_id: ad.library_id,
        request: {
          source_surface: "ad_detail",
          delivery_method: "DIRECT_CDN_DOWNLOAD",
          asset_kind: assetKind,
          creative_index: idx,
          include_thumbnail_fallback: assetKind === "video",
        },
      });
      const safe = safeExternalHref(res.target_url);
      if (!safe) {
        setDlMessage("URL CDN không hợp lệ.");
        return;
      }
      const a = document.createElement("a");
      a.href = safe;
      a.download = res.safe_filename;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      await customerApi.reportDownloadComplete(res.request_id).catch(() => null);
      setDlMessage(`Đã bắt đầu tải ${res.safe_filename}`);
    } catch (err) {
      setDlMessage(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể tải media.");
    }
  };

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center text-sm text-zinc-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải ADS Detail...
      </div>
    );
  }

  if (detailError || !ad) {
    const resolvedError =
      detailError ??
      ({
        title: "Không thể tải chi tiết quảng cáo",
        description: "Dữ liệu quảng cáo chưa sẵn sàng. Vui lòng thử lại.",
        action: "retry",
      } satisfies DetailErrorState);

    return (
      <div className="space-y-4">
        <Link href="/" className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-700 hover:text-zinc-950">
          <ArrowLeft className="h-3.5 w-3.5" /> Quay lại thư viện
        </Link>
        <div className="rounded-xl border border-zinc-200 bg-white p-6">
          <div className="flex items-start gap-2.5">
            <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
            <div className="min-w-0 space-y-1.5">
              <div className="text-sm font-semibold text-zinc-950">{resolvedError.title}</div>
              <p className="text-xs text-zinc-600">{resolvedError.description}</p>
              {resolvedError.code && (
                <p className="font-mono text-[11px] text-zinc-500">Mã: {resolvedError.code}</p>
              )}
            </div>
          </div>
          <div className="mt-4 flex flex-wrap gap-2">
            {resolvedError.action === "login" ? (
              <Link
                href={loginHrefForCurrentPage()}
                className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
              >
                Đăng nhập lại
              </Link>
            ) : (
              <button
                type="button"
                onClick={() => setRetryNonce((value) => value + 1)}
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

  const activeMedia = ad.media[selectedCreativeIdx] ?? ad.media[0];

  return (
    <div className="space-y-5">
      {/* Breadcrumb + Top Action Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-center gap-2 text-xs text-zinc-500">
          <Link
            href="/"
            className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 font-medium text-zinc-800 hover:bg-zinc-50"
          >
            <ArrowLeft className="h-3.5 w-3.5" /> Kho & Tìm kiếm
          </Link>
          <span>/</span>
          <span className="font-semibold text-zinc-950">Chi tiết quảng cáo</span>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            disabled={enrichBusy}
            onClick={() => void handleEnrichFromGateway()}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50 disabled:opacity-50"
          >
            {enrichBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
             Cập nhật dữ liệu quảng cáo
          </button>
          <button
            type="button"
            onClick={() =>
              void customerApi
                .saveFavorite({
                  platform: ad.platform,
                  library_id: ad.library_id,
                  advertisement_id: ad.advertisement_id ?? undefined,
                })
                .then(() => setSavedNotice(true))
            }
            className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium ${
              savedNotice
                ? "border-zinc-950 bg-zinc-950 text-white"
                : "border-zinc-200 bg-white text-zinc-900 hover:bg-zinc-50"
            }`}
          >
            <Bookmark className="h-3.5 w-3.5" />
            {savedNotice ? "Đã lưu yêu thích" : "Lưu quảng cáo"}
          </button>

          {activeMedia && (
            <button
              type="button"
              onClick={() =>
                void triggerDownload(
                  activeMedia.type === "video" ? "video" : "image",
                  selectedCreativeIdx,
                )
              }
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
            >
              <Download className="h-3.5 w-3.5" /> Tải Media
            </button>
          )}

          <Link
            href={(() => {
              const sp = new URLSearchParams({
                libraryId: ad.library_id,
                platform: ad.platform,
              });
              if (ad.country_code) sp.set("country", ad.country_code);
              if (ad.category) sp.set("industry", ad.category);
              if (ad.publisher_platforms?.[0]) sp.set("pubs", ad.publisher_platforms[0]);
              const mediaTypes = new Set(ad.media.map((m) => m.type));
              const fmt =
                mediaTypes.has("video") && mediaTypes.has("image")
                  ? "mixed"
                  : mediaTypes.has("video")
                    ? "video"
                    : ad.media.length > 1
                      ? "carousel"
                      : "image";
              sp.set("format", fmt);
              return `/campaigns?${sp.toString()}`;
            })()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0866FF] px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-[#0758d6]"
          >
            <Layers className="h-3.5 w-3.5" /> Lập kế hoạch chiến dịch tương tự
          </Link>
        </div>
      </div>

      {enrichNote && (
        <div className="rounded-lg border border-zinc-200 bg-white px-3.5 py-2 text-xs text-zinc-700">
          {enrichNote}
        </div>
      )}

      {/* Main Two-Column Reference Architecture */}
      <div className="grid gap-5 lg:grid-cols-12">
        {/* Left Column: Creative Player + Thumbnail Strip + Technical Metadata Card */}
        <div className="min-w-0 space-y-4 lg:col-span-5">
          <CreativeVariants ad={ad} onDownload={(kind, index) => void triggerDownload(kind, index)} />
          <div className="rounded-xl border border-zinc-200 bg-white p-3.5 space-y-3">
            <div className="relative aspect-[4/3] overflow-hidden rounded-lg border border-zinc-200 bg-zinc-100 flex items-center justify-center">
              {activeMedia && !mediaLoadError ? (
                activeMedia.type === "video" && playingVideo && safeExternalHref(activeMedia.url) ? (
                  <video
                    src={safeExternalHref(activeMedia.url) ?? undefined}
                    controls
                    playsInline
                    onError={() => setMediaLoadError(true)}
                    className="h-full w-full bg-black object-contain"
                  />
                ) : activeMedia.type === "video" ? (
                  <div className="relative flex h-full w-full items-center justify-center bg-zinc-900">
                    {activeMedia.thumbnail_url && safeExternalHref(activeMedia.thumbnail_url) && (
                      <img
                        src={safeExternalHref(activeMedia.thumbnail_url) ?? undefined}
                        alt={ad.title || ad.library_id}
                        referrerPolicy="no-referrer"
                        onError={() => setMediaLoadError(true)}
                        className="h-full w-full object-contain"
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => setPlayingVideo(true)}
                      className="absolute flex h-12 w-12 items-center justify-center rounded-full bg-zinc-950/85 text-white hover:bg-[#0866FF]"
                      aria-label="Phát video"
                    >
                      <Play className="h-5 w-5 translate-x-0.5" />
                    </button>
                  </div>
                ) : safeExternalHref(activeMedia.url) ? (
                  <img
                    src={safeExternalHref(activeMedia.url) ?? undefined}
                    alt={ad.title || ad.library_id}
                    referrerPolicy="no-referrer"
                    onError={() => setMediaLoadError(true)}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <span className="text-xs text-zinc-400">URL media không hợp lệ</span>
                )
              ) : mediaLoadError ? (
                <div className="flex flex-col items-center gap-1.5 px-4 text-center text-amber-700">
                  <AlertTriangle className="h-6 w-6" />
                  <span className="text-xs font-medium">
                    URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp
                  </span>
                </div>
              ) : (
                <span className="text-xs text-zinc-400">
                  {ad.creative_media_types.length > 0
                    ? "Media chưa được phép hiển thị"
                    : "Nguồn không cung cấp media"}
                </span>
              )}

              <span className="absolute left-2.5 top-2.5 rounded-md bg-zinc-950/80 px-2 py-0.5 text-[10px] font-medium uppercase text-white">
                {activeMedia?.type ?? "text"}
              </span>
              <span className={`absolute right-2.5 top-2.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold ${ad.status === "active" ? "border-green-200 bg-green-50 text-green-700" : ad.status === "paused" || ad.status === "inactive" ? "border-amber-200 bg-amber-50 text-amber-700" : "border-zinc-200 bg-white/95 text-zinc-600"}`}>
                {ad.status === "active" ? "Đang chạy (Active)" : ad.status}
              </span>
            </div>

            {/* Thumbnail selector strip */}
            {ad.media.length > 1 && (
              <div className="grid max-h-56 grid-cols-4 gap-2 overflow-y-auto">
                {ad.media.map((m, idx) => {
                  const thumb = safeExternalHref(m.thumbnail_url ?? m.url);
                  return (
                    <button
                      key={`${m.type}-${idx}`}
                      type="button"
                      onClick={() => {
                        setSelectedCreativeIdx(idx);
                        setPlayingVideo(false);
                      }}
                      className={`aspect-square overflow-hidden rounded-md border-2 bg-zinc-100 ${
                        selectedCreativeIdx === idx ? "border-zinc-950" : "border-zinc-200"
                      }`}
                    >
                      {thumb ? (
                        <img src={thumb} alt={`Creative ${idx + 1}`} referrerPolicy="no-referrer" className="h-full w-full object-cover" />
                      ) : (
                        <span className="text-[10px] text-zinc-500">#{idx + 1}</span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}

            <div className="flex flex-wrap gap-2">
              {activeMedia?.type === "video" && (
                <button
                  type="button"
                  onClick={() => void triggerDownload("video", selectedCreativeIdx)}
                  className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
                >
                  <Download className="h-3.5 w-3.5" /> Tải video
                </button>
              )}
              {activeMedia && (
                <button
                  type="button"
                  onClick={() =>
                    void triggerDownload(
                      activeMedia.type === "video" ? "thumbnail" : "image",
                      selectedCreativeIdx,
                    )
                  }
                  className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  {activeMedia.type === "video" ? "Tải thumbnail" : "Tải ảnh"}
                </button>
              )}
            </div>

            {dlMessage && (
              <div className="rounded-md bg-zinc-100 px-2.5 py-1.5 text-[11px] font-medium text-zinc-800">
                {dlMessage}
              </div>
            )}
            {caps && caps.unavailable_reasons.length > 0 && (
              <div className="text-[11px] text-zinc-500">
                Ghi chú tải: {caps.unavailable_reasons.join(", ")}
              </div>
            )}
          </div>

          {/* Technical Information Card (Left Bottom, matching reference) */}
          <div className="rounded-xl border border-zinc-200 bg-white p-4 space-y-3">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
              <Info className="h-4 w-4 text-zinc-600" /> Thông tin quảng cáo
            </h2>
            <dl className="divide-y divide-zinc-100 text-xs">
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Ad Library ID</dt>
                <dd className="flex items-center gap-1.5 font-mono font-medium text-zinc-950">
                  <span>{ad.library_id}</span>
                  <button
                    type="button"
                    onClick={() => {
                      void navigator.clipboard.writeText(ad.library_id);
                      setCopied(true);
                      setTimeout(() => setCopied(false), 1500);
                    }}
                    title="Sao chép Library ID"
                    className="rounded p-0.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-950"
                  >
                    <Copy className="h-3.5 w-3.5" />
                  </button>
                  {copied && <span className="text-[10px] text-zinc-500">OK</span>}
                </dd>
              </div>
              <div className="flex items-start justify-between gap-2 py-2">
                <dt className="shrink-0 text-zinc-500">Vị trí hiển thị</dt>
                <dd className="text-right">
                  <PlatformBadgeList
                    platforms={ad.publisher_platforms}
                    messagingDestinations={ad.messaging_destinations}
                    messageDestinationApp={ad.message_destination_app}
                  />
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Trạng thái</dt>
                <dd className="font-medium text-zinc-950">{ad.status}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Quốc gia / Ngôn ngữ</dt>
                <dd className="font-medium text-zinc-950">
                  {ad.country_code ?? "Chưa rõ"} / {ad.language ?? "Chưa rõ"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Ngày bắt đầu</dt>
                <dd className="tabular-nums font-medium text-zinc-950">{formatShortDate(ad.start_date)}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Ngày kết thúc</dt>
                <dd className="tabular-nums font-medium text-zinc-950">
                  {ad.end_date ? formatShortDate(ad.end_date) : "—"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Thời gian chạy</dt>
                <dd className="tabular-nums font-medium text-zinc-950">
                   {ad.active_duration_seconds != null
                    ? ad.active_duration_seconds < 86400
                      ? `${(ad.active_duration_seconds / 3600).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} giờ (nguồn)`
                      : `${(ad.active_duration_seconds / 86400).toLocaleString("vi-VN", { maximumFractionDigits: 1 })} ngày (nguồn)`
                    : ad.running_days !== null && ad.running_days !== undefined
                   ? `${ad.running_days} ngày`
                   : "Chưa đủ dữ liệu"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Số bản sao quan sát</dt>
                <dd className="tabular-nums font-medium text-zinc-950">
                  {ad.duplicate_count !== null && ad.duplicate_count !== undefined
                    ? ad.duplicate_count
                    : "Chưa đủ dữ liệu"}
                </dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Lần đầu phát hiện</dt>
                <dd className="tabular-nums font-medium text-zinc-950">{formatShortDate(ad.first_seen_at)}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Lần quét gần nhất</dt>
                <dd className="tabular-nums font-medium text-zinc-950">{formatShortDate(ad.last_seen_at)}</dd>
              </div>
              <div className="flex items-center justify-between py-2">
                <dt className="text-zinc-500">Nguồn dữ liệu</dt>
                <dd className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 font-mono text-[11px] font-medium text-zinc-800">
                  {ad.provider}
                </dd>
              </div>
            </dl>
          </div>
        </div>

        {/* Right Column: Fanpage + KPI Bento + SVG Line Chart + Related Ads */}
        <div className="min-w-0 space-y-4 lg:col-span-7">
          <AudienceTargeting ad={ad} />
          <AdvertiserTransparency ad={ad} />
          {/* Top Split Card: Fanpage Copy + KPI Bento */}
          <div className="rounded-xl border border-zinc-200 bg-white p-5">
            {/* Fanpage + Copy */}

            {/* KPI Bento Tiles (Strict real values or 'Chưa đủ dữ liệu') */}
            <div className="space-y-2.5">
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <TrendingUp className="h-3.5 w-3.5 text-blue-600" /> Scaling Score
                  </div>
                  <div className="mt-1 text-lg font-bold text-[#0866FF] tabular-nums">
                    {ad.scaling_score !== null && ad.scaling_score !== undefined
                      ? `${ad.scaling_score.toFixed(0)} / 100`
                      : "Chưa đủ dữ liệu"}
                  </div>
                  {ad.scaling_score == null && (
                    <div className="mt-0.5 truncate text-[10px] text-zinc-500">
                      {translateMissingReasons(ad.analytics.scaling_score.reason_codes)}
                    </div>
                  )}
                </div>
                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <Zap className="h-3.5 w-3.5 text-purple-600" /> Burst Index
                  </div>
                  <div className="mt-1 text-lg font-bold text-purple-700 tabular-nums">
                    {ad.burst_index !== null && ad.burst_index !== undefined
                      ? `${ad.burst_index.toFixed(0)} / 100`
                      : "Chưa đủ dữ liệu"}
                  </div>
                  {ad.burst_index == null && (
                    <div className="mt-0.5 truncate text-[10px] text-zinc-500">
                      {translateMissingReasons(ad.analytics.burst_index.reason_codes)}
                    </div>
                  )}
                </div>
                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <Activity className="h-3.5 w-3.5 text-emerald-600" /> Chất lượng dữ liệu
                  </div>
                  <div className="mt-1 text-xs font-semibold text-zinc-950">
                    {ad.analytics.data_quality === "AVAILABLE"
                      ? "Đầy đủ"
                      : ad.analytics.data_quality === "PARTIAL"
                        ? "Một phần"
                        : "Chưa đủ đầu vào"}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5">
                <div className="rounded-lg border border-zinc-200 bg-white p-3">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <Wallet className="h-3.5 w-3.5" /> Chi tiêu ước tính (Spend)
                  </div>
                  <div className="mt-1 text-sm font-bold text-orange-700 tabular-nums">
                    {formatAnalyticsMetric(ad.analytics.estimated_metrics.estimated_total_spend)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-200 bg-white p-3">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <Users className="h-3.5 w-3.5" /> Lượt tiếp cận (Reach)
                  </div>
                  <div className="mt-1 text-sm font-bold text-green-700 tabular-nums">
                    {formatAnalyticsMetric(ad.analytics.estimated_metrics.estimated_reach)}
                  </div>
                </div>
              </div>

              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                <div className="rounded-lg border border-zinc-200 bg-white p-2.5">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <MousePointerClick className="h-3 w-3 text-violet-600" /> CTR
                  </div>
                  <div className="mt-0.5 text-xs font-semibold text-zinc-950 tabular-nums">
                    {formatAnalyticsMetric(ad.analytics.performance_metrics.estimated_ctr)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-200 bg-white p-2.5">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <MessageCircle className="h-3 w-3 text-orange-600" /> Cost / Conv.
                  </div>
                  <div className="mt-0.5 text-xs font-semibold text-zinc-950 tabular-nums">
                    {formatAnalyticsMetric(ad.analytics.cost_metrics.estimated_cost_per_conversation)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-200 bg-white p-2.5">
                  <div className="flex items-center gap-1 text-[11px] text-zinc-500">
                    <Users className="h-3 w-3" /> Cost / Reach
                  </div>
                  <div className="mt-0.5 text-xs font-semibold text-zinc-950 tabular-nums">
                    {formatAnalyticsMetric(ad.analytics.cost_metrics.estimated_cost_per_reach)}
                  </div>
                </div>
              </div>

              <button
                type="button"
                onClick={() => setAnalyticsOpen((v) => !v)}
                className="flex w-full items-center justify-between rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs font-medium text-zinc-800 hover:bg-zinc-100"
              >
                <span>Xem đủ bảng 15 metric & phương pháp Low / Base / High</span>
                {analyticsOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
              </button>
            </div>
          </div>

          {analyticsOpen && (
            <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
              <div>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                  Volume & Spend
                </div>
                <MetricRow label="Chi tiêu ước tính (Total Spend)" metric={ad.analytics.estimated_metrics.estimated_total_spend} />
                <MetricRow label="Chi tiêu / ngày (Daily Spend)" metric={ad.analytics.estimated_metrics.estimated_daily_spend} />
                <MetricRow label="Impressions" metric={ad.analytics.estimated_metrics.estimated_impressions} />
                <MetricRow label="Tiếp cận (Reach)" metric={ad.analytics.estimated_metrics.estimated_reach} />
                <MetricRow label="Tần suất (Frequency)" metric={ad.analytics.estimated_metrics.estimated_frequency} />
              </div>
              <div>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                  Unit Costs
                </div>
                <MetricRow label="CPM" metric={ad.analytics.cost_metrics.estimated_cpm} />
                <MetricRow label="Cost per Reach" metric={ad.analytics.cost_metrics.estimated_cost_per_reach} />
                <MetricRow label="Cost per 1.000 Reach" metric={ad.analytics.cost_metrics.estimated_cost_per_1000_reach} />
                <MetricRow label="CPC" metric={ad.analytics.cost_metrics.estimated_cpc} />
                <MetricRow label="Cost per Conversation" metric={ad.analytics.cost_metrics.estimated_cost_per_conversation} />
              </div>
              <div>
                <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
                  Performance & Simulated Budget
                </div>
                <MetricRow label="CTR" metric={ad.analytics.performance_metrics.estimated_ctr} />
                <MetricRow label="Clicks ước tính" metric={ad.analytics.performance_metrics.estimated_clicks} />
                <MetricRow label="Conversations ước tính" metric={ad.analytics.performance_metrics.estimated_conversations} />
                <MetricRow label="Conversation Rate" metric={ad.analytics.performance_metrics.estimated_conversation_rate} />
                <MetricRow label="Projected Budget (Simulated)" metric={ad.analytics.budget_projection.projected_budget} />
              </div>
              <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-[11px] text-zinc-600 space-y-1">
                {ad.analytics.limitations.map((lim, i) => (
                  <div key={i}>• {lim}</div>
                ))}
              </div>
            </div>
          )}

        </div>
      </div>

      <AudienceDelivery ad={ad} />

          {/* Growth History Chart Card */}
          <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
                  <Activity className="h-4 w-4" /> Lịch sử & Hiệu suất quảng cáo
                </h2>
                <p className="text-[11px] text-zinc-500">
                  Dữ liệu snapshot thực tế kể từ ngày phát hiện đầu tiên; không nội suy lịch sử trước ngày quét.
                </p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setChartMetric("impressions")}
                    className={`rounded px-2.5 py-1 font-medium ${
                      chartMetric === "impressions" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
                    }`}
                  >
                    Impressions
                  </button>
                  <button
                    type="button"
                    onClick={() => setChartMetric("creatives")}
                    className={`rounded px-2.5 py-1 font-medium ${
                      chartMetric === "creatives" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
                    }`}
                  >
                    Số creative
                  </button>
                </div>
                <div className="flex gap-1">
                  {(["5d", "7d", "14d", "30d"] as const).map((w) => (
                    <button
                      key={w}
                      type="button"
                      onClick={() => setHistoryWindow(w)}
                      className={`rounded border px-2 py-1 text-[11px] font-medium ${
                        historyWindow === w
                          ? "border-zinc-950 bg-zinc-950 text-white"
                          : "border-zinc-200 bg-white text-zinc-700"
                      }`}
                    >
                      {w}
                    </button>
                  ))}
                </div>
              </div>
            </div>

             <SnapshotTrendChart
               snapshots={history?.snapshots ?? []}
               metricMode={chartMetric}
             />
          </section>

          {/* Related Ads Strip */}
          <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-zinc-950">Quảng cáo liên quan</h2>
              <div className="flex gap-1.5">
                {(
                  [
                    { id: "fanpage", label: "Cùng Fanpage" },
                    { id: "domain", label: "Cùng Domain" },
                    { id: "creative_group", label: "Bản sao tương tự" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setRelatedMode(opt.id)}
                    className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                      relatedMode === opt.id
                        ? "border-zinc-950 bg-zinc-950 text-white"
                        : "border-zinc-200 bg-white text-zinc-700"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

             {relatedNote && (
               <div className="rounded-lg border border-blue-100 bg-blue-50 px-3 py-2 text-xs text-blue-900">
                 {relatedNote}
               </div>
             )}

             {relatedAds.length > 0 ? (
               <div className="grid gap-3 sm:grid-cols-2">
                 {relatedAds.slice(0, 4).map((rel) => (
                   <div key={`${rel.ad.platform}:${rel.ad.library_id}`} className="space-y-1.5">
                     <AdCard ad={rel.ad} />
                     <div className="px-1 text-[10px] text-zinc-500">{rel.relation_note}</div>
                   </div>
                 ))}
               </div>
             ) : (
               <div className="flex flex-col gap-3 rounded-lg border border-zinc-100 bg-zinc-50 p-4 text-xs text-zinc-600 sm:flex-row sm:items-center sm:justify-between">
                 <span>Chưa ghi nhận quảng cáo liên quan trong kho nội bộ theo tiêu chí đã chọn.</span>
                 <button
                   type="button"
                   onClick={() => void loadRelatedFromGateway()}
                   disabled={relatedBusy}
                   className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-xs font-semibold text-zinc-900 hover:bg-zinc-100 disabled:opacity-50"
                 >
                   {relatedBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                   Tải thêm qua Gateway
                 </button>
               </div>
             )}
          </section>
    </div>
  );
}
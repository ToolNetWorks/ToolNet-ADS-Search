"use client";

import React, { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import {
  Activity,
  ArrowLeft,
  Bookmark,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  ExternalLink,
  Layers,
  Loader2,
  Play,
  Store,
} from "lucide-react";
import { ApiClientError, customerApi } from "@/lib/api";
import {
  formatAnalyticsMetric,
  formatNumeric,
  formatShortDate,
  safeExternalHref,
} from "@/lib/format";
import { PlatformBadgeList } from "@/components/ads/PlatformBadge";
import { AdCard } from "@/components/ads/AdCard";
import type {
  AdDownloadCapabilities,
  AdvertisementHistory,
  AnalyticsMetric,
  LocalSearchAd,
} from "@/types/api";

function MetricRow({ label, metric }: { label: string; metric: AnalyticsMetric }) {
  const unavailableReason =
    metric.status !== "AVAILABLE" && metric.reason_codes.length > 0
      ? metric.reason_codes[0]
      : null;
  return (
    <div className="flex flex-col gap-1 border-b border-zinc-100 py-2.5 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <div className="text-xs font-medium text-zinc-900">{label}</div>
        <div className="text-[11px] text-zinc-500">
          {metric.classification ?? "INSUFFICIENT_DATA"}
          {metric.methodology ? ` • ${metric.methodology}` : ""}
          {unavailableReason ? ` • ${unavailableReason}` : ""}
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

function AdDetailContent() {
  const params = useParams<{ libraryId: string }>();
  const searchParams = useSearchParams();
  const libraryId = decodeURIComponent(params.libraryId);
  const platform = searchParams.get("platform") ?? "meta";

  const [ad, setAd] = useState<LocalSearchAd | null>(null);
  const [caps, setCaps] = useState<AdDownloadCapabilities | null>(null);
  const [history, setHistory] = useState<AdvertisementHistory | null>(null);
  const [relatedMode, setRelatedMode] = useState<"fanpage" | "domain" | "creative_group">("fanpage");
  const [relatedAds, setRelatedAds] = useState<LocalSearchAd[]>([]);
  const [historyWindow, setHistoryWindow] = useState<"5d" | "7d" | "14d" | "30d">("30d");
  const [selectedCreativeIdx, setSelectedCreativeIdx] = useState(0);
  const [playingVideo, setPlayingVideo] = useState(false);
  const [analyticsOpen, setAnalyticsOpen] = useState(true);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [dlMessage, setDlMessage] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    let active = true;
    async function load() {
      setLoading(true);
      setErrorMsg(null);
      try {
        const detail = await customerApi.getAdDetail(libraryId, platform);
        if (!active) return;
        setAd(detail);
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
        setErrorMsg(
          err instanceof ApiClientError
            ? `${err.code}: ${err.message}`
            : "Không thể tải chi tiết quảng cáo.",
        );
      } finally {
        if (active) setLoading(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [libraryId, platform, historyWindow]);

  useEffect(() => {
    if (!ad) return;
    let active = true;
    async function loadRelated() {
      if (!ad) return;
      if (relatedMode === "fanpage" && !ad.page_id) {
        setRelatedAds([]);
        return;
      }
      if (relatedMode === "domain" && !ad.verified_domains.length) {
        setRelatedAds([]);
        return;
      }
      if (relatedMode === "creative_group" && !ad.creative_group_id) {
        setRelatedAds([]);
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
  }, [ad, relatedMode]);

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

  if (errorMsg || !ad) {
    return (
      <div className="space-y-4">
        <Link href="/" className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-700 hover:text-zinc-950">
          <ArrowLeft className="h-3.5 w-3.5" /> Quay lại thư viện
        </Link>
        <div className="rounded-xl border border-zinc-200 bg-white p-6 text-sm text-zinc-800">
          {errorMsg ?? "Không tìm thấy quảng cáo hoặc dữ liệu đã hết quyền truy cập."}
        </div>
      </div>
    );
  }

  const activeMedia = ad.media[selectedCreativeIdx] ?? ad.media[0];
  const safePageUrl = safeExternalHref(ad.page_url);
  const safeLandingUrl = safeExternalHref(ad.landing_url);
  const metaHref = `https://www.facebook.com/ads/library/?id=${encodeURIComponent(ad.library_id)}`;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <Link href="/" className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-700 hover:text-zinc-950">
          <ArrowLeft className="h-3.5 w-3.5" /> Quay lại tìm kiếm
        </Link>
        <div className="flex flex-wrap gap-2">
          <Link
            href={`/campaigns?libraryId=${encodeURIComponent(ad.library_id)}&platform=${encodeURIComponent(ad.platform)}`}
            className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-3.5 py-2 text-xs font-medium text-white hover:bg-zinc-800"
          >
            <Layers className="h-3.5 w-3.5" /> Xây dựng mẫu chiến dịch từ ADS này
          </Link>
          <button
            type="button"
            onClick={() => void customerApi.saveFavorite({ platform: ad.platform, library_id: ad.library_id, advertisement_id: ad.advertisement_id ?? undefined })}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
          >
            <Bookmark className="h-3.5 w-3.5" /> Lưu quảng cáo
          </button>
        </div>
      </div>

      {/* Header & Creative Grid */}
      <div className="grid gap-6 lg:grid-cols-12">
        <div className="space-y-4 lg:col-span-5">
          <div className="rounded-xl border border-zinc-200 bg-white p-4">
            <div className="aspect-video overflow-hidden rounded-lg border border-zinc-200 bg-zinc-100 flex items-center justify-center">
              {activeMedia ? (
                activeMedia.type === "video" && playingVideo && safeExternalHref(activeMedia.url) ? (
                  <video
                    src={safeExternalHref(activeMedia.url) ?? undefined}
                    controls
                    playsInline
                    className="h-full w-full bg-black object-contain"
                  />
                ) : activeMedia.type === "video" ? (
                  <div className="relative flex h-full w-full items-center justify-center">
                    {activeMedia.thumbnail_url && safeExternalHref(activeMedia.thumbnail_url) && (
                      <img
                        src={safeExternalHref(activeMedia.thumbnail_url) ?? undefined}
                        alt={ad.title || ad.library_id}
                        className="h-full w-full object-cover"
                      />
                    )}
                    <button
                      type="button"
                      onClick={() => setPlayingVideo(true)}
                      className="absolute flex items-center gap-1.5 rounded-full bg-zinc-950/90 px-4 py-2 text-xs font-medium text-white"
                    >
                      <Play className="h-3.5 w-3.5" /> Phát video
                    </button>
                  </div>
                ) : safeExternalHref(activeMedia.url) ? (
                  <img
                    src={safeExternalHref(activeMedia.url) ?? undefined}
                    alt={ad.title || ad.library_id}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <span className="text-xs text-zinc-400">Media URL không hợp lệ</span>
                )
              ) : (
                <span className="text-xs text-zinc-400">Không có media</span>
              )}
            </div>

            {ad.media.length > 1 && (
              <div className="mt-3 flex flex-wrap gap-1.5">
                {ad.media.map((m, idx) => (
                  <button
                    key={`${m.type}-${idx}`}
                    type="button"
                    onClick={() => {
                      setSelectedCreativeIdx(idx);
                      setPlayingVideo(false);
                    }}
                    className={`rounded border px-2.5 py-1 text-[11px] font-medium ${
                      selectedCreativeIdx === idx
                        ? "border-zinc-950 bg-zinc-950 text-white"
                        : "border-zinc-200 bg-zinc-50 text-zinc-700"
                    }`}
                  >
                    Creative #{idx + 1} ({m.type})
                  </button>
                ))}
              </div>
            )}

            <div className="mt-4 flex flex-wrap gap-2">
              {activeMedia?.type === "video" && (
                <button
                  type="button"
                  onClick={() => void triggerDownload("video", selectedCreativeIdx)}
                  className="inline-flex items-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
                >
                  <Download className="h-3.5 w-3.5" /> Tải video MP4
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
                  className="inline-flex items-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
                >
                  <Download className="h-3.5 w-3.5" />
                  {activeMedia.type === "video" ? "Tải thumbnail" : "Tải ảnh gốc"}
                </button>
              )}
            </div>

            {dlMessage && (
              <div className="mt-2 rounded bg-zinc-100 px-2.5 py-1.5 text-[11px] text-zinc-800">
                {dlMessage}
              </div>
            )}
            {caps && caps.unavailable_reasons.length > 0 && (
              <div className="mt-2 text-[11px] text-zinc-500">
                Trạng thái tải: {caps.unavailable_reasons.join(", ")}
              </div>
            )}
          </div>
        </div>

        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-2">
              <div className="flex items-center gap-3">
                <div className="flex h-10 w-10 items-center justify-center rounded-full border border-zinc-200 bg-zinc-100">
                  <Store className="h-5 w-5 text-zinc-700" />
                </div>
                <div>
                  <h1 className="text-base font-semibold text-zinc-950">
                    {ad.page_name || "Fanpage chưa rõ"}
                  </h1>
                  <div className="flex items-center gap-2 text-xs text-zinc-500 font-mono">
                    <span>Library ID: {ad.library_id}</span>
                    <button
                      type="button"
                      onClick={() => {
                        void navigator.clipboard.writeText(ad.library_id);
                        setCopied(true);
                        setTimeout(() => setCopied(false), 1500);
                      }}
                      className="inline-flex items-center gap-1 rounded border border-zinc-200 px-1.5 py-0.5 text-[11px] text-zinc-700 hover:bg-zinc-50"
                    >
                      <Copy className="h-3 w-3" /> {copied ? "Đã chép" : "Copy ID"}
                    </button>
                  </div>
                </div>
              </div>
              <span className="rounded-full border border-zinc-900 bg-zinc-900 px-2.5 py-0.5 text-xs font-medium text-white">
                {ad.status}
              </span>
            </div>

            <PlatformBadgeList
              platforms={ad.platforms}
              messageDestinationApp={ad.message_destination_app}
            />

            {ad.title && <h2 className="text-sm font-semibold text-zinc-900">{ad.title}</h2>}
            <p className="whitespace-pre-line text-xs leading-relaxed text-zinc-700">
              {ad.body || ad.description || "Không có nội dung văn bản."}
            </p>

            {/* Technical Metadata */}
            <div className="grid grid-cols-2 gap-3 rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs sm:grid-cols-3">
              <div>
                <div className="text-[11px] text-zinc-500">Bắt đầu chạy</div>
                <div className="font-medium text-zinc-900">{formatShortDate(ad.start_date)}</div>
              </div>
              <div>
                <div className="text-[11px] text-zinc-500">First detected</div>
                <div className="font-medium text-zinc-900">{formatShortDate(ad.first_seen_at)}</div>
              </div>
              <div>
                <div className="text-[11px] text-zinc-500">Last scanned</div>
                <div className="font-medium text-zinc-900">{formatShortDate(ad.last_seen_at)}</div>
              </div>
              <div>
                <div className="text-[11px] text-zinc-500">Quốc gia / Ngôn ngữ</div>
                <div className="font-medium text-zinc-900">
                  {ad.country_code ?? "Chưa rõ"} / {ad.language ?? "Chưa rõ"}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-zinc-500">Verified domains</div>
                <div className="truncate font-medium text-zinc-900">
                  {ad.verified_domains.length ? ad.verified_domains.join(", ") : "Chưa có domain xác minh"}
                </div>
              </div>
              <div>
                <div className="text-[11px] text-zinc-500">CTA</div>
                <div className="font-medium text-zinc-900">{ad.cta_text ?? "Không có CTA"}</div>
              </div>
            </div>

            <div className="flex flex-wrap gap-3 text-xs">
              <a
                href={metaHref}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium text-zinc-900 hover:underline"
              >
                Mở Meta Ads Library <ExternalLink className="h-3.5 w-3.5" />
              </a>
              {safePageUrl && (
                <a
                  href={safePageUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-zinc-900 hover:underline"
                >
                  Mở Fanpage <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
              {safeLandingUrl && (
                <a
                  href={safeLandingUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1 font-medium text-zinc-900 hover:underline"
                >
                  Mở Landing URL <ExternalLink className="h-3.5 w-3.5" />
                </a>
              )}
            </div>
          </div>

          {/* Collapsible 15-metric Analytics */}
          <div className="rounded-xl border border-zinc-200 bg-white p-5">
            <button
              type="button"
              onClick={() => setAnalyticsOpen((o) => !o)}
              className="flex w-full items-center justify-between text-left"
            >
              <div>
                <h2 className="text-sm font-semibold text-zinc-950">
                  Phân tích chi phí, hiệu suất & ngân sách mô phỏng (15 metrics — TASK 11.1)
                </h2>
                <p className="text-[11px] text-zinc-500">
                  Chất lượng dữ liệu: {ad.analytics.data_quality} • Low / Base / High
                </p>
              </div>
              {analyticsOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
            </button>

            {analyticsOpen && (
              <div className="mt-4 space-y-4">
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
                    Performance & Signals
                  </div>
                  <MetricRow label="CTR" metric={ad.analytics.performance_metrics.estimated_ctr} />
                  <MetricRow label="Clicks ước tính" metric={ad.analytics.performance_metrics.estimated_clicks} />
                  <MetricRow label="Conversations ước tính" metric={ad.analytics.performance_metrics.estimated_conversations} />
                  <MetricRow label="Conversation Rate" metric={ad.analytics.performance_metrics.estimated_conversation_rate} />
                  <MetricRow label="Projected Budget (Simulated)" metric={ad.analytics.budget_projection.projected_budget} />
                  <MetricRow label="Burst Index" metric={ad.analytics.burst_index} />
                  <MetricRow label="Scaling Score" metric={ad.analytics.scaling_score} />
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
      </div>

      {/* Growth History Timeline */}
      <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
              <Activity className="h-4 w-4" /> Lịch sử tăng trưởng quan sát (TASK 09)
            </h2>
            <p className="text-xs text-zinc-500">
              Chỉ hiển thị các mốc đã được snapshot từ ngày đầu quan sát; không suy diễn lịch sử trước ngày quét.
            </p>
          </div>
          <div className="flex gap-1">
            {(["5d", "7d", "14d", "30d"] as const).map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setHistoryWindow(w)}
                className={`rounded border px-2.5 py-1 text-xs font-medium ${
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

        {history && history.points.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-zinc-200 text-zinc-500">
                  <th className="py-2 pr-4 font-medium">Ngày snapshot</th>
                  <th className="py-2 pr-4 font-medium">Trạng thái</th>
                  <th className="py-2 pr-4 font-medium">Impressions nguồn</th>
                  <th className="py-2 pr-4 font-medium">Số creative quan sát</th>
                </tr>
              </thead>
              <tbody>
                {history.points.map((pt) => (
                  <tr key={pt.snapshot_date} className="border-b border-zinc-100">
                    <td className="py-2 pr-4 tabular-nums">{formatShortDate(pt.snapshot_date)}</td>
                    <td className="py-2 pr-4">{pt.status}</td>
                    <td className="py-2 pr-4 tabular-nums">
                      {pt.impressions_min ?? "N/A"} – {pt.impressions_max ?? "N/A"}
                    </td>
                    <td className="py-2 pr-4 tabular-nums">{pt.creative_count ?? "N/A"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <div className="rounded-lg border border-zinc-100 bg-zinc-50 p-4 text-xs text-zinc-500">
            Chưa đủ lịch sử snapshot trong cửa sổ {historyWindow}.
          </div>
        )}
      </section>

      {/* Related Ads */}
      <section className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-zinc-950">Quảng cáo liên quan trong kho nội bộ</h2>
          <div className="flex gap-1.5">
            {(
              [
                { id: "fanpage", label: "Cùng Fanpage" },
                { id: "domain", label: "Cùng Domain" },
                { id: "creative_group", label: "Creative tương đồng" },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setRelatedMode(opt.id)}
                className={`rounded-md border px-3 py-1 text-xs font-medium ${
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

        {relatedAds.length > 0 ? (
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {relatedAds.map((rel) => (
              <AdCard key={`${rel.platform}:${rel.library_id}`} ad={rel} />
            ))}
          </div>
        ) : (
          <div className="rounded-xl border border-zinc-200 bg-white p-6 text-xs text-zinc-500">
            Chưa ghi nhận quảng cáo liên quan theo tiêu chí đã chọn trong kho local.
          </div>
        )}
      </section>
    </div>
  );
}

export default function AdDetailPage() {
  return (
    <Suspense fallback={<div className="p-8 text-xs text-zinc-500">Đang tải...</div>}>
      <AdDetailContent />
    </Suspense>
  );
}

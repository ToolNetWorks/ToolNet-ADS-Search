"use client";

import React, { useState } from "react";
import Link from "next/link";
import {
  Activity,
  BarChart3,
  Bookmark,
  Check,
  Copy,
  Download,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Layers,
  Loader2,
  Play,
  Sparkles,
  Store,
} from "lucide-react";
import { customerApi, ApiClientError } from "@/lib/api";
import {
  formatNumeric,
  formatRangeDisplay,
  formatShortDate,
  safeExternalHref,
} from "@/lib/format";
import { PlatformBadgeList } from "@/components/ads/PlatformBadge";
import type { LocalSearchAd } from "@/types/api";

interface AdCardProps {
  ad: LocalSearchAd;
  onFindSimilar?: (ad: LocalSearchAd) => void;
  onSaved?: (ad: LocalSearchAd) => void;
  downloadSurface?: "ad_card" | "favorites";
}

type DownloadUiState = {
  status: "idle" | "authorizing" | "completed" | "unavailable" | "error";
  message?: string;
};

export function AdCard({
  ad,
  onFindSimilar,
  onSaved,
  downloadSurface = "ad_card",
}: AdCardProps) {
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [playingVideo, setPlayingVideo] = useState(false);
  const [dlState, setDlState] = useState<DownloadUiState>({ status: "idle" });

  const primaryMedia = ad.media[0];
  const hasVideo = ad.media.some((m) => m.type === "video");
  const hasImage = ad.media.some((m) => m.type === "image");

  const safePageHref = safeExternalHref(ad.page_url);
  const safeLandingHref = safeExternalHref(ad.landing_url);
  const metaLibraryHref = `https://www.facebook.com/ads/library/?id=${encodeURIComponent(ad.library_id)}`;

  const statusBadge =
    ad.status === "active"
      ? { label: "Active", cls: "border-green-200 bg-green-50 text-green-700" }
      : ad.status === "paused" || ad.status === "inactive"
        ? { label: "Paused / Inactive", cls: "border-amber-200 bg-amber-50 text-amber-700" }
        : { label: "Unknown", cls: "border-zinc-200 bg-white text-zinc-500" };

  const handleCopyLibraryId = async () => {
    try {
      await navigator.clipboard.writeText(ad.library_id);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      setCopied(false);
    }
  };

  const handleSaveFavorite = async () => {
    if (saving) return;
    setSaving(true);
    try {
      await customerApi.saveFavorite({
        platform: ad.platform,
        library_id: ad.library_id,
        advertisement_id: ad.advertisement_id ?? undefined,
      });
      setSaved(true);
      onSaved?.(ad);
    } catch (err) {
      const msg = err instanceof ApiClientError ? err.message : "Không thể lưu quảng cáo.";
      setDlState({ status: "error", message: msg });
    } finally {
      setSaving(false);
    }
  };

  const handleDownload = async (assetKind: "video" | "image" | "thumbnail") => {
    setDlState({ status: "authorizing", message: "Đang kiểm tra quyền & CDN..." });
    try {
      const resolution = await customerApi.resolveAdDownload({
        platform: ad.platform,
        library_id: ad.library_id,
        request: {
          source_surface: downloadSurface,
          delivery_method: "DIRECT_CDN_DOWNLOAD",
          asset_kind: assetKind,
          include_thumbnail_fallback: assetKind === "video",
        },
      });
      const safeTarget = safeExternalHref(resolution.target_url);
      if (!safeTarget) {
        setDlState({ status: "unavailable", message: "URL tải không hợp lệ." });
        return;
      }

      const link = document.createElement("a");
      link.href = safeTarget;
      link.download = resolution.safe_filename;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);

      await customerApi.reportDownloadComplete(resolution.request_id).catch(() => null);
      setDlState({
        status: "completed",
        message: `Đã chuyển tải (${resolution.safe_filename})`,
      });
    } catch (err) {
      if (err instanceof ApiClientError) {
        const isUnavailable = err.code === "DOWNLOAD_UNAVAILABLE" || err.status === 403 || err.status === 422;
        setDlState({
          status: isUnavailable ? "unavailable" : "error",
          message: `${err.code}: ${err.message}`,
        });
      } else {
        setDlState({ status: "error", message: "Không thể khởi tạo lượt tải." });
      }
    }
  };

  return (
    <article className="flex flex-col justify-between rounded-xl border border-zinc-200 bg-white p-4 shadow-xs hover:border-zinc-300">
      <div className="space-y-3">
        {/* Top Meta Header */}
        <div className="flex items-start justify-between gap-2">
          <div className="flex min-w-0 items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full border border-zinc-200 bg-zinc-100 text-zinc-600">
              <Store className="h-4 w-4" />
            </div>
            <div className="min-w-0">
              <div className="truncate text-sm font-semibold text-zinc-950">
                {ad.page_name || "Fanpage chưa rõ tên"}
              </div>
              <div className="flex items-center gap-2 text-[11px] text-zinc-500 font-mono">
                <span>ID: {ad.library_id}</span>
                {ad.country_code && <span>• {ad.country_code}</span>}
              </div>
            </div>
          </div>
          <span
            className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ${statusBadge.cls}`}
          >
            {statusBadge.label}
          </span>
        </div>

        {/* Distribution Platforms vs CTA destination */}
        <PlatformBadgeList
          platforms={ad.publisher_platforms}
          messagingDestinations={ad.messaging_destinations}
          messageDestinationApp={ad.message_destination_app}
        />

        {/* Text Preview */}
        <div className="space-y-1">
          {ad.title && (
            <h3 className="line-clamp-1 text-sm font-semibold text-zinc-900">{ad.title}</h3>
          )}
          <p className="line-clamp-3 text-xs leading-relaxed text-zinc-600">
            {ad.body || ad.description || "Không có nội dung văn bản đi kèm."}
          </p>
        </div>

        {/* Lazy Creative Viewer (Manual video playback only, no autoplay) */}
        <div className="relative overflow-hidden rounded-lg border border-zinc-200 bg-zinc-100 aspect-video flex items-center justify-center">
          {primaryMedia ? (
            primaryMedia.type === "video" ? (
              playingVideo && safeExternalHref(primaryMedia.url) ? (
                <video
                  src={safeExternalHref(primaryMedia.url) ?? undefined}
                  controls
                  playsInline
                  preload="metadata"
                  className="h-full w-full object-contain bg-black"
                />
              ) : (
                <div className="relative flex h-full w-full items-center justify-center">
                  {primaryMedia.thumbnail_url && safeExternalHref(primaryMedia.thumbnail_url) ? (
                    <img
                      src={safeExternalHref(primaryMedia.thumbnail_url) ?? undefined}
                      alt={ad.title || `Thumbnail ${ad.library_id}`}
                      loading="lazy"
                      className="h-full w-full object-cover"
                    />
                  ) : (
                    <Film className="h-8 w-8 text-zinc-400" />
                  )}
                  <button
                    type="button"
                    onClick={() => setPlayingVideo(true)}
                    className="absolute flex items-center gap-1.5 rounded-full bg-zinc-950/85 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-950"
                  >
                    <Play className="h-3.5 w-3.5" />
                    Phát video
                  </button>
                </div>
              )
            ) : safeExternalHref(primaryMedia.url) ? (
              <img
                src={safeExternalHref(primaryMedia.url) ?? undefined}
                alt={ad.title || `Creative ${ad.library_id}`}
                loading="lazy"
                className="h-full w-full object-cover"
              />
            ) : (
              <ImageIcon className="h-8 w-8 text-zinc-400" />
            )
          ) : (
            <div className="flex flex-col items-center gap-1 text-zinc-400">
              <ImageIcon className="h-7 w-7" />
              <span className="text-[11px]">Không có media công khai</span>
            </div>
          )}

          {ad.category && (
            <span className="absolute left-2 top-2 rounded bg-white/90 px-2 py-0.5 text-[10px] font-medium text-zinc-800 border border-zinc-200">
              {ad.category}
            </span>
          )}
        </div>

        {/* Observed & Estimated Metrics Summary */}
        <div className="grid grid-cols-2 gap-2 rounded-lg border border-zinc-200 bg-zinc-50 p-2.5 text-xs">
          <div>
            <div className="text-[11px] text-zinc-500">Chi tiêu ước tính</div>
            <div className="font-semibold text-orange-700 tabular-nums truncate">
              {formatRangeDisplay(
                ad.estimated_spend_min,
                ad.estimated_spend_max,
                ad.analytics.comparison_context?.currency ?? "",
              )}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-zinc-500">Tiếp cận ước tính</div>
            <div className="font-semibold text-green-700 tabular-nums truncate">
              {formatRangeDisplay(ad.estimated_reach_min, ad.estimated_reach_max)}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-zinc-500">Creative tương đồng</div>
            <div className="font-semibold text-zinc-900 tabular-nums">
              {ad.similar_creative_count !== null && ad.similar_creative_count !== undefined
                ? formatNumeric(ad.similar_creative_count)
                : "Chưa đủ dữ liệu"}
            </div>
          </div>
          <div>
            <div className="text-[11px] text-zinc-500">
              Số ngày chạy {ad.running_days_cutoff ? `(đến ${formatShortDate(ad.running_days_cutoff)})` : ""}
            </div>
            <div className="font-semibold text-zinc-900 tabular-nums">
              {ad.running_days !== null && ad.running_days !== undefined
                ? `${ad.running_days} ngày`
                : "Chưa rõ ngày chạy"}
            </div>
          </div>
        </div>

        {/* Growth Signals */}
        <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-zinc-600 tabular-nums">
          <span className="inline-flex items-center gap-1">
            <Activity className="h-3.5 w-3.5 text-purple-600" />
            Burst:{" "}
            <strong className="text-zinc-900">
              {ad.burst_index !== null && ad.burst_index !== undefined
                ? ad.burst_index.toFixed(1)
                : "N/A"}
            </strong>
          </span>
          <span className="inline-flex items-center gap-1">
            <Sparkles className="h-3.5 w-3.5 text-blue-600" />
            Scaling:{" "}
            <strong className="text-zinc-900">
              {ad.scaling_score !== null && ad.scaling_score !== undefined
                ? ad.scaling_score.toFixed(1)
                : "N/A"}
            </strong>
          </span>
          {ad.cta_text && (
            <span className="rounded border border-zinc-200 bg-white px-1.5 py-0.5 text-[10px] font-medium text-zinc-800">
              {ad.cta_text}
            </span>
          )}
        </div>
      </div>

      {/* Actions Footer */}
      <div className="mt-4 space-y-2 border-t border-zinc-200 pt-3">
        {dlState.status !== "idle" && dlState.message && (
          <div
            className={`rounded-md px-2.5 py-1.5 text-[11px] font-medium ${
              dlState.status === "completed"
                ? "bg-zinc-900 text-white"
                : dlState.status === "unavailable" || dlState.status === "error"
                  ? "border border-zinc-300 bg-zinc-100 text-zinc-800"
                  : "bg-zinc-100 text-zinc-700"
            }`}
          >
            {dlState.message}
          </div>
        )}

        <div className="flex flex-wrap gap-1.5">
          {hasVideo && (
            <button
              type="button"
              onClick={() => void handleDownload("video")}
              disabled={dlState.status === "authorizing"}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-900 hover:bg-zinc-50 disabled:opacity-50"
            >
              {dlState.status === "authorizing" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Download className="h-3.5 w-3.5" />
              )}
              Tải video
            </button>
          )}
          <button
            type="button"
            onClick={() => void handleDownload(hasImage ? "image" : "thumbnail")}
            disabled={dlState.status === "authorizing" || !primaryMedia}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-300 bg-white px-2.5 py-1 text-xs font-medium text-zinc-900 hover:bg-zinc-50 disabled:opacity-40"
          >
            <ImageIcon className="h-3.5 w-3.5" />
            {hasImage ? "Tải ảnh" : "Tải thumbnail"}
          </button>

          <button
            type="button"
            onClick={() => void handleCopyLibraryId()}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1 text-xs font-medium text-zinc-800 hover:bg-zinc-100"
          >
            {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            {copied ? "Đã chép ID" : "Sao chép Library ID"}
          </button>

          <button
            type="button"
            onClick={() => onFindSimilar?.(ad)}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-zinc-50 px-2.5 py-1 text-xs font-medium text-zinc-800 hover:bg-zinc-100"
          >
            <Layers className="h-3.5 w-3.5" />
            Tìm quảng cáo tương tự
          </button>

          <Link
            href={`/ads/${encodeURIComponent(ad.library_id)}?platform=${encodeURIComponent(ad.platform)}`}
            className="inline-flex items-center gap-1 rounded-md bg-zinc-950 px-2.5 py-1 text-xs font-medium text-white hover:bg-zinc-800"
          >
            <BarChart3 className="h-3.5 w-3.5" />
            Phân tích quảng cáo
          </Link>

          <button
            type="button"
            onClick={() => void handleSaveFavorite()}
            disabled={saving}
            className={`inline-flex items-center gap-1 rounded-md border px-2.5 py-1 text-xs font-medium ${
              saved
                ? "border-zinc-900 bg-zinc-900 text-white"
                : "border-zinc-200 bg-white text-zinc-800 hover:bg-zinc-50"
            }`}
          >
            <Bookmark className="h-3.5 w-3.5" />
            {saved ? "Đã lưu" : "Lưu quảng cáo"}
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-3 pt-1 text-[11px] text-zinc-500">
          <a
            href={metaLibraryHref}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 hover:text-zinc-900"
          >
            Meta Ads Library <ExternalLink className="h-3 w-3" />
          </a>
          {safePageHref && (
            <a
              href={safePageHref}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 hover:text-zinc-900"
            >
              Mở Fanpage <ExternalLink className="h-3 w-3" />
            </a>
          )}
          {safeLandingHref ? (
            <a
              href={safeLandingHref}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1 hover:text-zinc-900"
            >
              Landing Page <ExternalLink className="h-3 w-3" />
            </a>
          ) : (
            <span className="text-zinc-400">Landing Page: không khả dụng</span>
          )}
        </div>
      </div>
    </article>
  );
}

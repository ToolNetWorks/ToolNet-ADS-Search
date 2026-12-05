"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import {
  BarChart3,
  Bookmark,
  Check,
  Clock,
  Copy,
  Download,
  ExternalLink,
  Film,
  Image as ImageIcon,
  Layers,
  Loader2,
  MoreHorizontal,
  Play,
  Store,
} from "lucide-react";
import { customerApi, ApiClientError } from "@/lib/api";
import {
  formatNumeric,
  formatShortDate,
  safeExternalHref,
  translateMissingReasons,
} from "@/lib/format";
import { PlatformBadgeList } from "@/components/ads/PlatformBadge";
import { AdDetailEstimateOverview } from "./AdDetailEstimateOverview";
import { Button, Badge, Card, Dropdown, DropdownItem } from "@/components/ui";
import { cn } from "@/lib/cn";
import type { LocalSearchAd } from "@/types/api";

interface AdCardV2Props {
  ad: LocalSearchAd;
  onFindSimilar?: (ad: LocalSearchAd) => void;
  onSaved?: (ad: LocalSearchAd) => void;
  downloadSurface?: "ad_card" | "favorites";
}

type DownloadUiState = {
  status: "idle" | "authorizing" | "completed" | "unavailable" | "error";
  message?: string;
};

export function AdCardV2({
  ad,
  onFindSimilar,
  onSaved,
  downloadSurface = "ad_card",
}: AdCardV2Props) {
  const [copied, setCopied] = useState(false);
  const [saved, setSaved] = useState(false);
  const [saving, setSaving] = useState(false);
  const [playingVideo, setPlayingVideo] = useState(false);
  const [mediaLoadError, setMediaLoadError] = useState(false);
  const [thumbnailError, setThumbnailError] = useState(false);
  const [mediaLoading, setMediaLoading] = useState(true);
  const [dlState, setDlState] = useState<DownloadUiState>({ status: "idle" });

  const primaryMedia = ad.media.find((media) => safeExternalHref(media.url));
  const hasVideo = ad.media.some((m) => m.type === "video");
  const hasImage = ad.media.some((m) => m.type === "image");

  useEffect(() => {
    setMediaLoadError(false);
    setThumbnailError(false);
    setMediaLoading(true);
    setPlayingVideo(false);
  }, [ad.library_id, primaryMedia?.url, primaryMedia?.thumbnail_url]);

  const safePrimaryUrl = safeExternalHref(primaryMedia?.url);
  const safeThumbUrl = safeExternalHref(primaryMedia?.thumbnail_url);

  const volume = ad.analytics.estimated_metrics;
  const burstReasons = ad.analytics.burst_index.reason_codes;
  const dupReasons = ad.analytics.duplicate_statistics.reason_codes;
  const analyticsNote =
    volume.estimated_total_spend.status !== "AVAILABLE"
      ? "Chưa đủ dữ liệu chi tiêu"
      : null;
  const growthNote =
    ad.burst_index == null
      ? translateMissingReasons(burstReasons, "Chưa đủ lịch sử nhiều ngày")
      : null;

  const safePageHref = safeExternalHref(ad.page_url);
  const safeLandingHref = safeExternalHref(ad.landing_url);
  const metaLibraryHref = `https://www.facebook.com/ads/library/?id=${encodeURIComponent(ad.library_id)}`;

  const getStatusConfig = () => {
    switch (ad.status) {
      case "active":
        return { label: "Đang chạy", variant: "success" as const, dot: true };
      case "paused":
      case "inactive":
        return { label: "Tạm dừng", variant: "warning" as const, dot: true };
      default:
        return { label: "Không rõ", variant: "default" as const, dot: false };
    }
  };

  const statusConfig = getStatusConfig();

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
          message: err.message,
        });
      } else {
        setDlState({ status: "error", message: "Không thể khởi tạo lượt tải." });
      }
    }
  };

  return (
    <Card variant="bordered" padding="md" className="flex min-w-0 flex-col h-full transition-all duration-120 hover:border-[var(--color-primary-border)] hover:shadow-[var(--shadow-md)]">
      {/* Top Meta Header */}
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--color-primary-subtle)] text-[var(--color-primary)]">
            <Store className="h-4 w-4" />
          </div>
          <div className="min-w-0">
            <div className="truncate text-sm font-semibold text-[var(--color-text-primary)]">
              {ad.page_name || "Fanpage chưa rõ tên"}
            </div>
            <div className="flex flex-wrap items-center gap-1.5 break-all text-[11px] text-[var(--color-text-tertiary)] font-mono">
              <span>ID: {ad.library_id}</span>
              {ad.country_code && <span>• {ad.country_code}</span>}
            </div>
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1">
          <Badge variant={statusConfig.variant} size="sm" dot={statusConfig.dot}>
            {statusConfig.label}
          </Badge>
          {ad.running_days !== null && ad.running_days !== undefined && (
            <Badge variant="subtle" size="xs" className="gap-1">
              <Clock className="h-2.5 w-2.5" />
              {ad.running_days} ngày
            </Badge>
          )}
        </div>
      </div>

      {/* Distribution Platforms */}
      <div className="mb-3">
        <PlatformBadgeList
          platforms={ad.publisher_platforms}
          messagingDestinations={ad.messaging_destinations}
          messageDestinationApp={ad.message_destination_app}
        />
      </div>

      {/* Creative Viewer */}
      <div className={cn(
        "relative mb-3 flex items-center justify-center overflow-hidden rounded-lg bg-[var(--color-neutral-50)]",
        primaryMedia && !mediaLoadError ? "aspect-video" : "min-h-24 p-3",
      )}>
        {primaryMedia && !mediaLoadError && !playingVideo && mediaLoading &&
          (primaryMedia.type === "image" || (safeThumbUrl && !thumbnailError)) && (
          <div className="absolute inset-0 z-10 flex items-center justify-center bg-[var(--color-neutral-50)]" role="status" aria-label="Đang tải media">
            <Loader2 className="h-5 w-5 animate-spin text-[var(--color-text-quaternary)]" />
          </div>
        )}
        {primaryMedia && safePrimaryUrl && !mediaLoadError ? (
          primaryMedia.type === "video" ? (
            playingVideo ? (
              <video
                src={safePrimaryUrl}
                controls
                playsInline
                preload="metadata"
                onError={() => setMediaLoadError(true)}
                className="h-full w-full object-contain bg-black"
              />
            ) : (
              <div className="relative flex h-full w-full items-center justify-center bg-zinc-900">
                {safeThumbUrl && !thumbnailError ? (
                  <img
                    src={safeThumbUrl}
                    alt={ad.title || `Thumbnail ${ad.library_id}`}
                    loading="lazy"
                    referrerPolicy="no-referrer"
                    onLoad={() => setMediaLoading(false)}
                    onError={() => { setThumbnailError(true); setMediaLoading(false); }}
                    className="h-full w-full object-cover"
                  />
                ) : (
                  <div className="flex flex-col items-center gap-2 pb-12 text-zinc-300">
                    <Film className="h-8 w-8" />
                    <span className="text-xs">{thumbnailError ? "Không tải được ảnh xem trước" : "Video chưa có ảnh xem trước"}</span>
                  </div>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => setPlayingVideo(true)}
                  className="absolute bottom-3 bg-black/75 text-white hover:bg-[var(--color-primary)]"
                >
                  <Play className="h-3.5 w-3.5" />
                  Phát video
                </Button>
              </div>
            )
          ) : (
            <img
              src={safePrimaryUrl}
              alt={ad.title || `Creative ${ad.library_id}`}
              loading="lazy"
              referrerPolicy="no-referrer"
              onLoad={() => setMediaLoading(false)}
              onError={() => setMediaLoadError(true)}
              className="h-full w-full object-cover"
            />
          )
        ) : mediaLoadError ? (
          <div className="flex flex-col items-center gap-1.5 px-4 text-center text-[var(--color-warning-text)]">
            <svg
              className="h-6 w-6"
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
            <span className="text-xs font-medium">
              URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp
            </span>
          </div>
        ) : (
          <div className="flex flex-col items-center gap-1 text-[var(--color-text-quaternary)]">
            <ImageIcon className="h-7 w-7" />
            <span className="text-xs">
              {ad.creative_media_types.length > 0
                ? "Media chưa được phép hiển thị"
                : "Nguồn không cung cấp media"}
            </span>
          </div>
        )}

        {/* Category badge */}
        {ad.category && (
          <span className="absolute left-2 top-2 rounded bg-white/95 px-2 py-0.5 text-[10px] font-medium text-[var(--color-text-secondary)] border border-[var(--color-border-hairline)] shadow-xs">
            {ad.category}
          </span>
        )}

        {/* Media count badge */}
        {ad.media.length > 1 && (
          <span className="absolute right-2 top-2 rounded bg-black/75 px-2 py-0.5 text-[10px] font-medium text-white tabular-nums">
            {ad.media.length} media
          </span>
        )}
      </div>

      {/* Text Preview */}
      <div className="space-y-1.5 mb-3">
        {ad.title && (
          <h3 className="line-clamp-1 text-sm font-semibold text-[var(--color-text-primary)]">{ad.title}</h3>
        )}
        <p className="line-clamp-3 text-xs leading-relaxed text-[var(--color-text-secondary)]">
          {ad.body || ad.description || "Không có nội dung văn bản đi kèm."}
        </p>
      </div>

      {/* Metrics Summary */}
      <div className="grid grid-cols-2 gap-2 mb-3 rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] p-2.5 text-xs">
        <AdDetailEstimateOverview ad={ad} compact />
        <div>
          <div className="text-[10px] text-[var(--color-text-tertiary)]">Creative trùng / tương đồng</div>
          <div className="font-semibold text-[var(--color-text-primary)] tabular-nums truncate">
            {ad.duplicate_count !== null && ad.duplicate_count !== undefined
              ? `${formatNumeric(ad.duplicate_count)} trùng${ad.similar_creative_count ? ` • ${formatNumeric(ad.similar_creative_count)} tương đồng` : ""}`
              : ad.similar_creative_count !== null && ad.similar_creative_count !== undefined
              ? formatNumeric(ad.similar_creative_count)
              : translateMissingReasons(dupReasons, "Chưa quét creative")}
          </div>
        </div>
        <div>
          <div className="text-[10px] text-[var(--color-text-tertiary)]">
            Số ngày chạy {ad.running_days_cutoff ? `(đến ${formatShortDate(ad.running_days_cutoff)})` : ""}
          </div>
          <div className="font-semibold text-[var(--color-text-primary)] tabular-nums">
            {ad.running_days !== null && ad.running_days !== undefined
              ? `${ad.running_days} ngày`
              : "Chưa rõ ngày bắt đầu"}
          </div>
        </div>
      </div>

      {/* Growth Signals */}
      <div className="space-y-1.5 mb-3">
        <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-[var(--color-text-tertiary)] tabular-nums">
          <span className="inline-flex items-center gap-1" title={growthNote ?? undefined}>
            <svg className="h-3.5 w-3.5 text-[var(--color-analytics-purple)]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M13 7h8m0 0v8m0-8l-8 8-4-4-6 6" />
            </svg>
            Burst:
            <strong className="text-[var(--color-text-primary)]">
              {ad.burst_index !== null && ad.burst_index !== undefined
                ? ad.burst_index.toFixed(1)
                : "Chưa đủ dữ liệu"}
            </strong>
          </span>
          <span className="inline-flex items-center gap-1" title={growthNote ?? undefined}>
            <svg className="h-3.5 w-3.5 text-[var(--color-primary)]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z" />
              <path d="M20 3v4" /><path d="M22 5h-4" /><path d="M4 17v2" /><path d="M5 18H3" />
            </svg>
            Scaling:
            <strong className="text-[var(--color-text-primary)]">
              {ad.scaling_score !== null && ad.scaling_score !== undefined
                ? ad.scaling_score.toFixed(1)
                : "Chưa đủ dữ liệu"}
            </strong>
          </span>
          {ad.cta_text && (
            <Badge variant="outline" size="xs">
              {ad.cta_text}
            </Badge>
          )}
        </div>
        {(analyticsNote || growthNote) && (
          <div className="truncate text-[10px] text-[var(--color-text-quaternary)]" title={`${analyticsNote ?? ""} ${growthNote ?? ""}`}>
            Lý do thiếu: {analyticsNote ?? growthNote}
          </div>
        )}
      </div>

      {/* Actions Footer */}
      <div className="mt-auto border-t border-[var(--color-border-hairline)] pt-3 space-y-2">
        {dlState.status !== "idle" && dlState.message && (
          <div
            className={cn(
              "rounded-md px-2.5 py-1.5 text-xs font-medium",
              dlState.status === "completed"
                ? "bg-[var(--color-neutral-900)] text-white"
                : dlState.status === "unavailable" || dlState.status === "error"
                ? "border border-[var(--color-border-hairline)] bg-[var(--color-neutral-100)] text-[var(--color-text-secondary)]"
                : "bg-[var(--color-neutral-100)] text-[var(--color-text-tertiary)]"
            )}
          >
            {dlState.message}
          </div>
        )}

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={`/ads/${encodeURIComponent(ad.library_id)}?platform=${encodeURIComponent(ad.platform)}`}
            className="inline-flex items-center gap-1 rounded-md bg-[var(--color-primary)] px-2.5 py-1 text-xs font-medium text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]"
          >
            <BarChart3 className="h-3.5 w-3.5" />
            Phân tích
          </Link>

          <Button
            variant={saved ? "secondary" : "ghost"}
            size="xs"
            onClick={() => void handleSaveFavorite()}
            disabled={saving}
            className="gap-1"
          >
            <Bookmark className="h-3.5 w-3.5" />
            {saved ? "Đã lưu" : "Lưu"}
          </Button>
          <Dropdown
            align="end"
            trigger={<Button variant="ghost" size="xs" aria-label={`Thêm thao tác cho ${ad.library_id}`}><MoreHorizontal className="h-4 w-4" />Thêm</Button>}
          >
            {hasVideo && <DropdownItem icon={<Download className="h-4 w-4" />} onSelect={() => void handleDownload("video")} disabled={dlState.status === "authorizing"}>Tải video</DropdownItem>}
            {primaryMedia && <DropdownItem icon={<ImageIcon className="h-4 w-4" />} onSelect={() => void handleDownload(hasImage ? "image" : "thumbnail")} disabled={dlState.status === "authorizing"}>{hasImage ? "Tải ảnh" : "Tải thumbnail"}</DropdownItem>}
            <DropdownItem icon={copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />} onSelect={() => void handleCopyLibraryId()}>{copied ? "Đã chép ID" : "Sao chép Library ID"}</DropdownItem>
            {onFindSimilar && <DropdownItem icon={<Layers className="h-4 w-4" />} onSelect={() => onFindSimilar(ad)}>Tìm tương tự</DropdownItem>}
            <DropdownItem asChild><a href={metaLibraryHref} target="_blank" rel="noopener noreferrer">Meta Ads Library<ExternalLink className="h-3 w-3" /></a></DropdownItem>
            {safePageHref && <DropdownItem asChild><a href={safePageHref} target="_blank" rel="noopener noreferrer">Fanpage<ExternalLink className="h-3 w-3" /></a></DropdownItem>}
            {safeLandingHref && <DropdownItem asChild><a href={safeLandingHref} target="_blank" rel="noopener noreferrer">Landing Page<ExternalLink className="h-3 w-3" /></a></DropdownItem>}
          </Dropdown>
        </div>
      </div>
    </Card>
  );
}

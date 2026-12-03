"use client";

import { useState } from "react";
import { Play, AlertTriangle, Download, Copy } from "lucide-react";
import { safeExternalHref } from "@/lib/format";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailCreativeMediaGalleryProps {
  ad: LocalSearchAd;
  selectedCreativeIdx: number;
  onSelectCreative: (idx: number) => void;
  onDownloadMedia: (assetKind: "video" | "image" | "thumbnail", idx: number) => void;
  onCopyLibraryId: () => void;
  dlMessage: string | null;
  capsUnavailableReasons: string[];
}

export function AdDetailCreativeMediaGallery({
  ad,
  selectedCreativeIdx,
  onSelectCreative,
  onDownloadMedia,
  onCopyLibraryId,
  dlMessage,
  capsUnavailableReasons,
}: AdDetailCreativeMediaGalleryProps) {
  const [playingVideo, setPlayingVideo] = useState(false);
  const [mediaLoadError, setMediaLoadError] = useState(false);
  const [copied, setCopied] = useState(false);

  const activeMedia = ad.media[selectedCreativeIdx] ?? ad.media[0];

  return (
    <div className="min-w-0 space-y-4">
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
          <span className={`absolute right-2.5 top-2.5 rounded-full border px-2.5 py-0.5 text-[10px] font-semibold ${
            ad.status === "active"
              ? "border-green-200 bg-green-50 text-green-700"
              : ad.status === "paused" || ad.status === "inactive"
                ? "border-amber-200 bg-amber-50 text-amber-700"
                : "border-zinc-200 bg-white/95 text-zinc-600"
          }`}>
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
                    onSelectCreative(idx);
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
              onClick={() => void onDownloadMedia("video", selectedCreativeIdx)}
              className="inline-flex flex-1 items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-2.5 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
            >
              <Download className="h-3.5 w-3.5" /> Tải video
            </button>
          )}
          {activeMedia && (
            <button
              type="button"
              onClick={() =>
                void onDownloadMedia(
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
        {capsUnavailableReasons.length > 0 && (
          <div className="text-[11px] text-zinc-500">
            Ghi chú tải: {capsUnavailableReasons.join(", ")}
          </div>
        )}
      </div>

      {/* Technical Information Card */}
      <div className="rounded-xl border border-zinc-200 bg-white p-4 space-y-3">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
          <span className="h-4 w-4 text-zinc-600">ℹ️</span> Thông tin quảng cáo
        </h2>
        <dl className="divide-y divide-zinc-100 text-xs">
          <div className="flex items-center justify-between py-2">
            <dt className="text-zinc-500">Ad Library ID</dt>
            <dd className="flex items-center gap-1.5 font-mono font-medium text-zinc-950">
              <span>{ad.library_id}</span>
              <button
                type="button"
                onClick={() => {
                  onCopyLibraryId();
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
              <span className="inline-flex flex-wrap gap-1.5">
                {ad.publisher_platforms?.map((p, i) => (
                  <span key={i} className="rounded-full border border-zinc-200 bg-white px-2 py-0.5 text-[10px] font-medium text-zinc-700">
                    {p}
                  </span>
                ))}
                {ad.messaging_destinations?.map((d, i) => (
                  <span key={i} className="rounded-full border border-zinc-200 bg-white px-2 py-0.5 text-[10px] font-medium text-zinc-700">
                    {d}
                  </span>
                ))}
                {ad.message_destination_app && (
                  <span className="rounded-full border border-zinc-200 bg-white px-2 py-0.5 text-[10px] font-medium text-zinc-700">
                    {ad.message_destination_app}
                  </span>
                )}
              </span>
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
            <dd className="tabular-nums font-medium text-zinc-950">
              {ad.start_date ? new Date(ad.start_date).toLocaleDateString("vi-VN") : "—"}
            </dd>
          </div>
          <div className="flex items-center justify-between py-2">
            <dt className="text-zinc-500">Ngày kết thúc</dt>
            <dd className="tabular-nums font-medium text-zinc-950">
              {ad.end_date ? new Date(ad.end_date).toLocaleDateString("vi-VN") : "—"}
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
            <dd className="tabular-nums font-medium text-zinc-950">
              {ad.first_seen_at ? new Date(ad.first_seen_at).toLocaleDateString("vi-VN") : "—"}
            </dd>
          </div>
          <div className="flex items-center justify-between py-2">
            <dt className="text-zinc-500">Lần quét gần nhất</dt>
            <dd className="tabular-nums font-medium text-zinc-950">
              {ad.last_seen_at ? new Date(ad.last_seen_at).toLocaleDateString("vi-VN") : "—"}
            </dd>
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
  );
}
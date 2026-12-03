"use client";

import Link from "next/link";
import { ArrowLeft, RefreshCw, Bookmark, Download, Layers } from "lucide-react";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailHeaderProps {
  ad: LocalSearchAd;
  enrichBusy: boolean;
  savedNotice: boolean;
  selectedCreativeIdx: number;
  onEnrichFromGateway: () => void;
  onSaveFavorite: () => void;
  onDownloadMedia: (assetKind: "video" | "image" | "thumbnail", idx: number) => void;
}

export function AdDetailHeader({
  ad,
  enrichBusy,
  savedNotice,
  selectedCreativeIdx,
  onEnrichFromGateway,
  onSaveFavorite,
  onDownloadMedia,
}: AdDetailHeaderProps) {
  const activeMedia = ad.media[selectedCreativeIdx] ?? ad.media[0];

  return (
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-2 text-xs text-zinc-500">
        <Link
          href="/"
          className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 font-medium text-zinc-800 hover:bg-zinc-50"
        >
          <ArrowLeft className="h-3.5 w-3.5" /> Tìm kiếm quảng cáo
        </Link>
        <span>/</span>
        <span className="font-semibold text-zinc-950">Chi tiết quảng cáo</span>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          disabled={enrichBusy}
          onClick={onEnrichFromGateway}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50 disabled:opacity-50"
        >
          {enrichBusy ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : <RefreshCw className="h-3.5 w-3.5" />}
           Cập nhật dữ liệu quảng cáo
        </button>
        <button
          type="button"
          onClick={onSaveFavorite}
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
              void onDownloadMedia(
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
  );
}
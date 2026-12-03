"use client";

import { Loader2 } from "lucide-react";
import { AdCard } from "./AdCard";
import type { RelatedAdsPage } from "@/types/api";

interface AdDetailRelatedAdsSectionProps {
  relatedAds: RelatedAdsPage["items"];
  relatedMode: "fanpage" | "domain" | "creative_group";
  relatedNote: string | null;
  relatedBusy: boolean;
  onChangeRelatedMode: (mode: "fanpage" | "domain" | "creative_group") => void;
  onLoadRelatedFromGateway: () => void;
}

export function AdDetailRelatedAdsSection({
  relatedAds,
  relatedMode,
  relatedNote,
  relatedBusy,
  onChangeRelatedMode,
  onLoadRelatedFromGateway,
}: AdDetailRelatedAdsSectionProps) {
  return (
    <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-sm font-semibold text-zinc-950">Quảng cáo liên quan</h2>
        <div className="flex gap-1.5">
          {([
            { id: "fanpage", label: "Cùng Fanpage" },
            { id: "domain", label: "Cùng Domain" },
            { id: "creative_group", label: "Bản sao tương tự" },
          ] as const).map((opt) => (
            <button
              key={opt.id}
              type="button"
              onClick={() => onChangeRelatedMode(opt.id)}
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
            onClick={() => void onLoadRelatedFromGateway()}
            disabled={relatedBusy}
            className="inline-flex shrink-0 items-center justify-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 py-1.5 text-xs font-semibold text-zinc-900 hover:bg-zinc-100 disabled:opacity-50"
          >
            {relatedBusy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Tải thêm qua Gateway
          </button>
        </div>
      )}
    </section>
  );
}
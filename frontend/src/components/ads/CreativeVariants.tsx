"use client";

import { useState } from "react";
import { ExternalLink } from "lucide-react";
import { safeExternalHref } from "@/lib/format";
import type { AdMedia, LocalSearchAd } from "@/types/api";

function asText(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function variantMedia(value: unknown): AdMedia[] {
  if (!Array.isArray(value)) return [];
  return value.flatMap((item: unknown) => {
    if (typeof item !== "object" || item === null || !("type" in item) || !("url" in item)) return [];
    if ((item.type !== "image" && item.type !== "video") || typeof item.url !== "string") return [];
    return [{ type: item.type, url: item.url, thumbnail_url: "thumbnail_url" in item ? asText(item.thumbnail_url) : null }];
  });
}

export function CreativeVariants({ ad, onDownload }: { ad: LocalSearchAd; onDownload: (kind: "image" | "video", index: number) => void }) {
  const [selected, setSelected] = useState(0);
  const [expanded, setExpanded] = useState(false);
  const variants = ad.creative_variants ?? [];
  const variant = variants[selected];
  const media = variantMedia(variant?.media);
  const copy = asText(variant?.body) || ad.body || ad.description;
  const title = asText(variant?.title) || ad.title;
  const cta = asText(variant?.cta_text) || ad.cta_text || ad.cta_type;
  const landing = safeExternalHref(asText(variant?.landing_url) || ad.landing_url);
  const page = safeExternalHref(ad.page_url);
  const avatar = safeExternalHref(ad.page_avatar_url);
  return (
    <section className="min-w-0 space-y-4 rounded-xl border border-zinc-200 bg-white p-4">
      <div className="flex items-center gap-3">
        {avatar ? <img src={avatar} alt="" referrerPolicy="no-referrer" className="h-11 w-11 rounded-full object-cover" /> : <div className="flex h-11 w-11 items-center justify-center rounded-full bg-blue-50 font-semibold text-[#0866FF]">{(ad.page_name || "AD").slice(0, 2)}</div>}
        <div className="min-w-0"><h1 className="break-words text-base font-semibold">{ad.page_name || "Nguồn chưa cung cấp tên Fanpage"}</h1><p className="mt-0.5 break-all text-[11px] text-zinc-500">{ad.page_id && /^\d+$/.test(ad.page_id) ? `Fanpage ID · ${ad.page_id}` : "Chưa xác minh Fanpage"}</p></div>
      </div>
      <div className="flex flex-wrap gap-3 text-xs text-[#0866FF]">
        {page && <a href={page} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1">Xem Fanpage <ExternalLink className="h-3 w-3" /></a>}
        <a href={`https://www.facebook.com/ads/library/?id=${encodeURIComponent(ad.library_id)}`} target="_blank" rel="noopener noreferrer">Meta Ads Library ↗</a>
      </div>
      <div className="border-t border-zinc-100 pt-3">
        <h2 className="text-sm font-semibold">Phiên bản quảng cáo {ad.ad_variant_count != null ? `· ${ad.ad_variant_count}` : ad.has_multiple_versions ? "· Có nhiều phiên bản" : ""}</h2>
        <p className="mt-1 text-[11px] text-zinc-500">{variants.length ? `Truy xuất được ${variants.length} phiên bản từ nguồn.` : "Nguồn chưa trả danh sách phiên bản có thể truy xuất."} {ad.ad_variant_count == null ? "Chưa có số phiên bản xác nhận; số media và bản sao được đếm riêng." : "Số phiên bản do nguồn công bố."}</p>
      </div>
      {variants.length > 0 && <div className="flex max-w-full flex-wrap gap-1.5" role="tablist" aria-label="Phiên bản quảng cáo">{variants.map((_, index) => <button key={index} role="tab" aria-selected={selected === index} type="button" onClick={() => { setSelected(index); setExpanded(false); }} className={`rounded-lg border px-3 py-1.5 text-xs ${selected === index ? "border-[#0866FF] bg-blue-50 text-[#0866FF]" : "border-zinc-200 text-zinc-600"}`}>Phiên bản {index + 1}</button>)}</div>}
      {title && <h3 className="break-words text-sm font-semibold">{title}</h3>}
      {copy && <div><p className={`whitespace-pre-line break-words text-sm leading-relaxed text-zinc-700 ${expanded ? "" : "line-clamp-6"}`}>{copy}</p>{copy.length > 360 && <button type="button" onClick={() => setExpanded(!expanded)} className="mt-1 text-xs font-semibold text-[#0866FF]">{expanded ? "Thu gọn" : "Xem thêm"}</button>}</div>}
      {media.map((item, index) => {
        const url = safeExternalHref(item.url);
        if (!url) return null;
        const storedIndex = ad.media.findIndex((stored) => stored.type === item.type && stored.url === item.url);
        return <div key={`${selected}-${index}`} className="space-y-2">{item.type === "video" ? <video src={url} poster={safeExternalHref(item.thumbnail_url) ?? undefined} controls playsInline preload="none" className="max-h-[540px] w-full rounded-lg bg-black object-contain" /> : <img src={url} alt={`Phiên bản ${selected + 1}, media ${index + 1}`} referrerPolicy="no-referrer" className="max-h-[540px] w-full rounded-lg object-contain" />}{storedIndex >= 0 && <button type="button" onClick={() => onDownload(item.type, storedIndex)} className="text-xs font-medium text-[#0866FF]">Tải {item.type === "video" ? "video" : "ảnh"} phiên bản này</button>}</div>;
      })}
      {cta && <p className="text-xs font-semibold text-zinc-700">CTA: {cta}</p>}
      {landing && <a href={landing} target="_blank" rel="noopener noreferrer" className="block break-all text-xs text-[#0866FF]">{landing}</a>}
      {!!ad.grouped_ad_ids?.length && <details className="text-xs text-zinc-500"><summary>Library ID được nguồn nhóm cùng quảng cáo</summary><p className="mt-2 break-all">{ad.grouped_ad_ids.join(", ")}</p></details>}
    </section>
  );
}

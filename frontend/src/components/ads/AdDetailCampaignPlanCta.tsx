"use client";

import Link from "next/link";
import { Layers } from "lucide-react";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailCampaignPlanCtaProps {
  ad: LocalSearchAd;
}

export function AdDetailCampaignPlanCta({ ad }: AdDetailCampaignPlanCtaProps) {
  return (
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
  );
}
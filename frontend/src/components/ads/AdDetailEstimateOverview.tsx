"use client";

import { Wallet, Users, MousePointerClick, MessageCircle } from "lucide-react";
import { formatAnalyticsMetric } from "@/lib/format";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailEstimateOverviewProps {
  ad: LocalSearchAd;
}

export function AdDetailEstimateOverview({ ad }: AdDetailEstimateOverviewProps) {
  const estimatedSpend = ad.analytics.estimated_metrics.estimated_total_spend;
  const estimatedReach = ad.analytics.estimated_metrics.estimated_reach;
  const estimatedCtr = ad.analytics.performance_metrics.estimated_ctr;
  const estimatedCostPerConv = ad.analytics.cost_metrics.estimated_cost_per_conversation;

  return (
    <div className="space-y-2.5">
      <div className="grid grid-cols-2 gap-2.5">
        <div className="rounded-lg border border-zinc-200 bg-white p-3">
          <div className="flex items-center gap-1 text-[11px] text-zinc-500">
            <Wallet className="h-3.5 w-3.5" /> Chi tiêu ước tính (Spend)
          </div>
          <div className="mt-1 text-sm font-bold text-orange-700 tabular-nums">
            {formatAnalyticsMetric(estimatedSpend)}
          </div>
        </div>
        <div className="rounded-lg border border-zinc-200 bg-white p-3">
          <div className="flex items-center gap-1 text-[11px] text-zinc-500">
            <Users className="h-3.5 w-3.5" /> Lượt tiếp cận (Reach)
          </div>
          <div className="mt-1 text-sm font-bold text-green-700 tabular-nums">
            {formatAnalyticsMetric(estimatedReach)}
          </div>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <div className="rounded-lg border border-zinc-200 bg-white p-2.5">
          <div className="flex items-center gap-1 text-[11px] text-zinc-500">
            <MousePointerClick className="h-3 w-3 text-violet-600" /> CTR
          </div>
          <div className="mt-0.5 text-xs font-semibold text-zinc-950 tabular-nums">
            {formatAnalyticsMetric(estimatedCtr)}
          </div>
        </div>
        <div className="rounded-lg border border-zinc-200 bg-white p-2.5">
          <div className="flex items-center gap-1 text-[11px] text-zinc-500">
            <MessageCircle className="h-3 w-3 text-orange-600" /> Cost / Conv.
          </div>
          <div className="mt-0.5 text-xs font-semibold text-zinc-950 tabular-nums">
            {formatAnalyticsMetric(estimatedCostPerConv)}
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
    </div>
  );
}
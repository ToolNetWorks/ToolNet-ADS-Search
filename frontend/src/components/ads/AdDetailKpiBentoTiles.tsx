"use client";

import { TrendingUp, Zap, Activity, Users, MousePointerClick, MessageCircle } from "lucide-react";
import { AdDetailKpiStatCard } from "./AdDetailKpiStatCard";
import { AdDetailEstimateOverview } from "./AdDetailEstimateOverview";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailKpiBentoTilesProps {
  ad: LocalSearchAd;
}

export function AdDetailKpiBentoTiles({ ad }: AdDetailKpiBentoTilesProps) {
  return (
    <div className="space-y-2.5">
      {/* Top row: Scaling Score, Burst Index, Data Quality */}
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <AdDetailKpiStatCard
          icon={<TrendingUp className="h-3.5 w-3.5 text-blue-600" />}
          label="Scaling Score"
          metric={ad.analytics.scaling_score}
        />
        <AdDetailKpiStatCard
          icon={<Zap className="h-3.5 w-3.5 text-purple-600" />}
          label="Burst Index"
          metric={ad.analytics.burst_index}
        />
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

      {/* Middle row: Spend, Reach */}
      <AdDetailEstimateOverview ad={ad} />

      {/* Bottom row: CTR, Cost/Conv, Cost/Reach */}
      <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
        <AdDetailKpiStatCard
          icon={<MousePointerClick className="h-3 w-3 text-violet-600" />}
          label="CTR"
          metric={ad.analytics.performance_metrics.estimated_ctr}
        />
        <AdDetailKpiStatCard
          icon={<MessageCircle className="h-3 w-3 text-orange-600" />}
          label="Cost / Conv."
          metric={ad.analytics.cost_metrics.estimated_cost_per_conversation}
        />
        <AdDetailKpiStatCard
          icon={<Users className="h-3 w-3" />}
          label="Cost / Reach"
          metric={ad.analytics.cost_metrics.estimated_cost_per_reach}
        />
      </div>
    </div>
  );
}
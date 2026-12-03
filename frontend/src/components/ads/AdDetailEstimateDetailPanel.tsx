"use client";

import { ChevronUp, ChevronDown } from "lucide-react";
import { useState } from "react";
import { AdDetailMetricRow } from "./AdDetailMetricRow";
import type { LocalSearchAd } from "@/types/api";

interface AdDetailEstimateDetailPanelProps {
  ad: LocalSearchAd;
  initiallyOpen?: boolean;
}

export function AdDetailEstimateDetailPanel({ ad, initiallyOpen = false }: AdDetailEstimateDetailPanelProps) {
  const [analyticsOpen, setAnalyticsOpen] = useState(initiallyOpen);

  return (
    <div className="space-y-2.5">
      <button
        type="button"
        onClick={() => setAnalyticsOpen((v) => !v)}
        className="flex w-full items-center justify-between rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2 text-xs font-medium text-zinc-800 hover:bg-zinc-100"
      >
        <span>Xem đủ bảng 15 metric & phương pháp Low / Base / High</span>
        {analyticsOpen ? <ChevronUp className="h-4 w-4" /> : <ChevronDown className="h-4 w-4" />}
      </button>

      {analyticsOpen && (
        <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
          <div>
            <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
              Volume & Spend
            </div>
            <AdDetailMetricRow
              label="Chi tiêu ước tính (Total Spend)"
              metric={ad.analytics.estimated_metrics.estimated_total_spend}
            />
            <AdDetailMetricRow
              label="Chi tiêu / ngày (Daily Spend)"
              metric={ad.analytics.estimated_metrics.estimated_daily_spend}
            />
            <AdDetailMetricRow
              label="Impressions"
              metric={ad.analytics.estimated_metrics.estimated_impressions}
            />
            <AdDetailMetricRow
              label="Tiếp cận (Reach)"
              metric={ad.analytics.estimated_metrics.estimated_reach}
            />
            <AdDetailMetricRow
              label="Tần suất (Frequency)"
              metric={ad.analytics.estimated_metrics.estimated_frequency}
            />
          </div>
          <div>
            <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
              Unit Costs
            </div>
            <AdDetailMetricRow
              label="CPM"
              metric={ad.analytics.cost_metrics.estimated_cpm}
            />
            <AdDetailMetricRow
              label="Cost per Reach"
              metric={ad.analytics.cost_metrics.estimated_cost_per_reach}
            />
            <AdDetailMetricRow
              label="Cost per 1.000 Reach"
              metric={ad.analytics.cost_metrics.estimated_cost_per_1000_reach}
            />
            <AdDetailMetricRow
              label="CPC"
              metric={ad.analytics.cost_metrics.estimated_cpc}
            />
            <AdDetailMetricRow
              label="Cost per Conversation"
              metric={ad.analytics.cost_metrics.estimated_cost_per_conversation}
            />
          </div>
          <div>
            <div className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-zinc-500">
              Performance & Simulated Budget
            </div>
            <AdDetailMetricRow
              label="CTR"
              metric={ad.analytics.performance_metrics.estimated_ctr}
            />
            <AdDetailMetricRow
              label="Clicks ước tính"
              metric={ad.analytics.performance_metrics.estimated_clicks}
            />
            <AdDetailMetricRow
              label="Conversations ước tính"
              metric={ad.analytics.performance_metrics.estimated_conversations}
            />
            <AdDetailMetricRow
              label="Conversation Rate"
              metric={ad.analytics.performance_metrics.estimated_conversation_rate}
            />
            <AdDetailMetricRow
              label="Projected Budget (Simulated)"
              metric={ad.analytics.budget_projection.projected_budget}
            />
          </div>
          <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-[11px] text-zinc-600 space-y-1">
            {ad.analytics.limitations.map((lim, i) => (
              <div key={i}>• {lim}</div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
import type { LocalSearchAd } from "@/types/api";
import { formatAnalyticsMetric } from "@/lib/format";

export function AdDetailEstimateOverview({ ad }: { ad: LocalSearchAd }) {
  const v = ad.analytics.estimated_metrics;
  return (
    <div className="my-3 grid grid-cols-2 gap-2">
      {(
        [
          ["Tổng chi tiêu", v.estimated_total_spend],
          ["Số người tiếp cận", v.estimated_reach],
        ] as const
      ).map(([name, metric]) => (
        <div
          key={name}
          className="min-w-0 rounded-lg border border-blue-100 bg-blue-50 p-3"
        >
          <div className="text-xs text-zinc-700">{name}</div>
          <strong className="text-base text-blue-950">
            {formatAnalyticsMetric(metric)}
          </strong>
        </div>
      ))}
    </div>
  );
}

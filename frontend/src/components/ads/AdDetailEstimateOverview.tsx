import type { LocalSearchAd } from "@/types/api";
import { formatAnalyticsMetric } from "@/lib/format";

export function AdDetailEstimateOverview({ ad, compact = false }: { ad: LocalSearchAd; compact?: boolean }) {
  const v = ad.analytics.estimated_metrics;
  return (
    <div className={compact ? "contents" : "my-3 grid grid-cols-2 gap-2"}>
      {(
        [
          ["Chi tiêu", v.estimated_total_spend],
          ["Tiếp cận", v.estimated_reach],
        ] as const
      ).map(([name, metric]) => (
        <div
          key={name}
          className={compact ? "min-w-0" : "min-w-0 rounded-lg border border-blue-100 bg-blue-50 p-3"}
        >
          <div className="text-xs text-zinc-700">{name} {metric.calculation_mode === "SOURCE" ? "từ nguồn" : "ước tính"}</div>
          <strong className={compact ? "text-xs tabular-nums text-blue-950" : "text-base text-blue-950"}>
            {formatAnalyticsMetric(metric)}
          </strong>
        </div>
      ))}
    </div>
  );
}

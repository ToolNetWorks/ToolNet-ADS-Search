import { formatAnalyticsMetric, formatNumeric } from "@/lib/format";
import type { LocalSearchAd } from "@/types/api";

export function AdDetailEstimateOverview({ ad, compact = false }: { ad: LocalSearchAd; compact?: boolean }) {
  const { estimated_total_spend, estimated_reach } = ad.analytics.estimated_metrics;
  const metrics = [["Chi tiêu", estimated_total_spend], ["Tiếp cận", estimated_reach]] as const;
  const sourceReach = [
    ad.eu_total_reach != null ? `EU ${formatNumeric(ad.eu_total_reach)}` : null,
    ad.uk_total_reach != null ? `UK ${formatNumeric(ad.uk_total_reach)}` : null,
  ].filter(Boolean).join(" · ");
  return (
    <div className={compact ? "contents" : "my-3 grid gap-2 sm:grid-cols-2"}>
      {metrics.map(([name, metric]) => {
        if (name === "Tiếp cận" && sourceReach) {
          return <div key={name} className={compact ? "min-w-0" : "rounded-lg bg-blue-50 p-3"}>
            <div className="text-xs text-zinc-700">Reach do nguồn công bố</div>
            <strong className="text-sm tabular-nums text-blue-950">{sourceReach}</strong>
          </div>;
        }
        const label = metric.calculation_mode === "SOURCE" ? "từ nguồn" : "ước tính";
        const scenarios = metric.status === "AVAILABLE" && metric.calculation_mode !== "SIMULATED" ? metric.scenarios : null;
        const heading = <div className="text-xs text-zinc-700">{name} {label}</div>;
        if (!scenarios || compact || metric.lower_bound === metric.upper_bound) {
          return <div key={name} className={compact ? "min-w-0" : "rounded-lg bg-blue-50 p-3"}>
            {heading}
            <strong className="text-sm tabular-nums text-blue-950">
              {scenarios ? formatAnalyticsMetric(metric) : "Chưa đủ dữ liệu"}
            </strong>
          </div>;
        }
        return <div key={name} className="min-w-0 rounded-lg bg-blue-50 p-3">
          {heading}
          <dl className="mt-2 grid grid-cols-3 gap-2 text-xs tabular-nums">
            {([["low", "Thấp"], ["base", "Cơ sở"], ["high", "Cao"]] as const).map(([key, title]) => (
              <div key={key}><dt className="text-zinc-600">{title}</dt>
                <dd className={key === "base" ? "font-bold text-blue-950" : "text-zinc-900"}>
                  {formatNumeric(scenarios[key])}{metric.currency && ` ${metric.currency}`}
                </dd>
              </div>
            ))}
          </dl>
        </div>;
      })}
    </div>
  );
}

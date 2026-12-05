import { formatAnalyticsMetric, formatNumeric, formatRangeDisplay } from "@/lib/format";
import { AdDeliveryScenario } from "./AdDeliveryScenario";
import type { LocalSearchAd } from "@/types/api";

export function AdDetailEstimateOverview({ ad, compact = false }: { ad: LocalSearchAd; compact?: boolean }) {
  const { estimated_total_spend, estimated_reach } = ad.analytics.estimated_metrics;
  const metrics = [["Chi tiêu", estimated_total_spend], ["Tiếp cận", estimated_reach]] as const;
  const reachScopes = [["EU", ad.eu_total_reach], ["UK", ad.uk_total_reach], ["VN", ad.vn_total_reach], ["Global", ad.global_reach]] as const;
  const sourceReach = reachScopes.filter(([, value]) => value != null)
    .map(([scope, value]) => `${scope} ${formatNumeric(value)}`).join(" · ");
  const reported = estimated_total_spend.calculation_mode === "SOURCE" ? estimated_total_spend : null;
  const lo = ad.spend_min ?? reported?.lower_bound, hi = ad.spend_max ?? reported?.upper_bound;
  const currency = ad.currency ?? reported?.currency;
  const unit = currency ? ` ${currency}` : "";
  let publishedSpend = ad.spend_text ?? (typeof ad.spend === "string" ? ad.spend : null);
  if (lo != null && hi != null) publishedSpend = formatRangeDisplay(lo, hi, currency ?? "");
  else if (lo != null) publishedSpend = `Từ ${formatNumeric(lo)}${unit}`;
  else if (hi != null) publishedSpend = `Tối đa ${formatNumeric(hi)}${unit}`;
  const available = metrics.filter(([, m]) => m.status === "AVAILABLE" && m.calculation_mode !== "SIMULATED"
    && (m.value != null || m.lower_bound != null || m.upper_bound != null || m.scenarios != null));
  const simulation = ad.predictive?.mode === "SCENARIO" ? ad.predictive : null;
  if (!publishedSpend && !sourceReach && !available.length && !simulation) return null;
  return (
    <div className="grid min-w-0 grid-cols-[repeat(auto-fit,minmax(min(100%,10rem),1fr))] gap-x-3 gap-y-2 empty:hidden">
      {publishedSpend && <div className={compact ? "min-w-0" : "rounded-lg bg-slate-50 px-3 py-2"}>
        <div className="text-xs text-zinc-700">Chi tiêu do nguồn công bố</div>
        <strong className="text-sm tabular-nums text-blue-950">{publishedSpend}</strong>
      </div>}
      {sourceReach && <div className={compact ? "min-w-0" : "rounded-lg bg-slate-50 px-3 py-2"}>
        <div className="text-xs text-zinc-700">Reach do nguồn công bố</div>
        <strong className="text-sm tabular-nums text-blue-950">{sourceReach}</strong>
      </div>}
      {available.map(([name, metric]) => {
        if (name === "Chi tiêu" && publishedSpend && (metric.calculation_mode === "SOURCE" || compact)) return null;
        if (name === "Tiếp cận" && compact && sourceReach) return null;
        const label = metric.calculation_mode === "SOURCE" ? "từ nguồn" : "ước tính";
        const scenarios = metric.scenarios;
        const heading = <div className="text-xs text-zinc-700">{name} {label}{metric.status === "AVAILABLE" && ad.analytics.comparison_context?.metric_scope && ` · ${ad.analytics.comparison_context.metric_scope.geographic_scope.replace(/^(country|region):/, "")}`}</div>;
        if (!scenarios || compact || metric.lower_bound === metric.upper_bound) {
          return <div key={name} className={compact ? "min-w-0" : "rounded-lg bg-slate-50 px-3 py-2"}>
            {heading}
            <strong className="text-sm tabular-nums text-blue-950">
              {formatAnalyticsMetric(metric)}
            </strong>
          </div>;
        }
        return <div key={name} className="min-w-0 rounded-lg bg-slate-50 px-3 py-2">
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
      {simulation && <AdDeliveryScenario key={ad.platform + "/" + ad.library_id} result={simulation} compact={compact} />}
    </div>
  );
}

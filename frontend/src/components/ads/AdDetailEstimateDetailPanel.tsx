import { AdDetailMetricRow } from "./AdDetailMetricRow";
import type { AnalyticsMetric, LocalSearchAd } from "@/types/api";

export function AdDetailEstimateDetailPanel({ ad }: { ad: LocalSearchAd }) {
  const a = ad.analytics;
  const v = a.estimated_metrics,
    c = a.cost_metrics,
    p = a.performance_metrics;
  const metrics: [string, AnalyticsMetric][] = [
    ["Tổng chi tiêu", v.estimated_total_spend],
    ["Chi tiêu trung bình/ngày", v.estimated_daily_spend],
    ["Lượt hiển thị", v.estimated_impressions],
    ["Số người tiếp cận", v.estimated_reach],
    ["Tần suất hiển thị", v.estimated_frequency],
    ["Chi phí mỗi 1.000 lượt hiển thị", c.estimated_cpm],
    ["Chi phí mỗi người tiếp cận", c.estimated_cost_per_reach],
    ["Chi phí mỗi 1.000 người tiếp cận", c.estimated_cost_per_1000_reach],
    ["Chi phí mỗi lượt nhấp", c.estimated_cpc],
    ["Chi phí mỗi hội thoại", c.estimated_cost_per_conversation],
    ["Tỷ lệ nhấp", p.estimated_ctr],
    ["Lượt nhấp", p.estimated_clicks],
    ["Số hội thoại", p.estimated_conversations],
    ["Tỷ lệ hội thoại", p.estimated_conversation_rate],
    ["Ngân sách dự kiến", a.budget_projection.projected_budget],
  ];
  const available = metrics.filter(([, metric]) =>
    metric?.status === "AVAILABLE" && metric.calculation_mode !== "SIMULATED" &&
    (metric.scenarios != null || metric.value != null || metric.lower_bound != null || metric.upper_bound != null));
  if (available.length === 0) return null;

  return (
    <details className="border-t border-slate-100 pt-2">
      <summary className="cursor-pointer py-1.5 text-sm font-medium text-slate-700">Chỉ số chi tiết ({available.length})</summary>
      <div className="grid grid-cols-3 gap-2 bg-zinc-50 px-1 py-2 text-right text-xs font-semibold sm:grid-cols-[minmax(10rem,2fr)_repeat(3,minmax(0,1fr))]">
        <span className="hidden text-left sm:block">Chỉ số</span>
        <span>Thấp</span>
        <span>Cơ sở</span>
        <span>Cao</span>
      </div>
      {available.map(([label, metric]) => (
        <AdDetailMetricRow key={label} label={label} metric={metric} />
      ))}
    </details>
  );
}

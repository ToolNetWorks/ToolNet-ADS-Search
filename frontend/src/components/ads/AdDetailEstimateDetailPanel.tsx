import { formatShortDate, safeExternalHref } from "@/lib/format";
import { AdDetailMetricRow } from "./AdDetailMetricRow";
import type { AdAnalytics, AnalyticsMetric, LocalSearchAd } from "@/types/api";

export function AnalyticsTable({ analytics: a }: { analytics: AdAnalytics }) {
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
  return (
    <div aria-label="15 chỉ số hiệu suất">
      <div className="grid grid-cols-3 gap-2 bg-zinc-50 px-1 py-2 text-right text-xs font-semibold sm:grid-cols-[minmax(10rem,2fr)_repeat(3,minmax(0,1fr))]">
        <span className="hidden text-left sm:block">Chỉ số</span>
        <span>Thấp</span>
        <span>Cơ sở</span>
        <span>Cao</span>
      </div>
      {metrics.map(([label, metric]) => (
        <AdDetailMetricRow key={label} label={label} metric={metric} />
      ))}
    </div>
  );
}
export function AdDetailEstimateDetailPanel({
  ad,
  initiallyOpen = false,
}: {
  ad: LocalSearchAd;
  initiallyOpen?: boolean;
}) {
  return (
    <details open={initiallyOpen} className="my-3">
      <summary className="cursor-pointer py-2 text-sm font-semibold">
        Bảng 15 chỉ số hiệu suất
      </summary>
      <AnalyticsTable analytics={ad.analytics} />
      {ad.analytics.benchmark_configuration?.some(item => safeExternalHref(item.source_reference)) && (
        <details className="my-2 text-xs text-zinc-700">
          <summary>Nguồn và phương pháp tính</summary>
          {ad.analytics.benchmark_configuration.map(item => {
            const url = safeExternalHref(item.source_reference);
            if (!url) return null;
            return <p key={item.kind} className="my-2">{item.methodology}{" "}
              <a className="underline" href={url} target="_blank" rel="noreferrer">{new URL(url).hostname}</a>
              {item.last_updated && ` · Cập nhật ${formatShortDate(item.last_updated)}`}
            </p>;
          })}
        </details>
      )}
    </details>
  );
}

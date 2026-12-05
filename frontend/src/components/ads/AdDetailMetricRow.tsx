import { formatNumeric } from "@/lib/format";
import type { AnalyticsMetric } from "@/types/api";

export function metricAmount(value: string | number, metric: AnalyticsMetric) {
  if (metric.unit === "fraction")
    return `${formatNumeric(Number(value) * 100)} %`;
  return `${formatNumeric(value)}${metric.currency ? " " + metric.currency : ""}`;
}

export function AdDetailMetricRow({
  label,
  metric,
}: {
  label: string;
  metric: AnalyticsMetric;
}) {
  const values = metric.calculation_mode === "SIMULATED" ? null : metric.scenarios;
  const source = metric.is_benchmark
    ? "Mốc tham chiếu"
    : metric.calculation_mode === "SOURCE"
      ? "Từ nguồn"
      : "Ước tính";
  return (
    <div className="grid grid-cols-3 gap-x-2 border-b border-zinc-100 py-2 text-right text-xs tabular-nums sm:grid-cols-[minmax(10rem,2fr)_repeat(3,minmax(0,1fr))]">
      <div className="col-span-3 mb-1 text-left font-medium text-zinc-900 sm:col-span-1">
        {label}{" "}
        <small className="block font-normal text-zinc-500">
            {source}
            {metric.calculation_mode === "ESTIMATED" && ` · Độ tin cậy ${({high: "cao", medium: "trung bình", low: "thấp", unavailable: "chưa xác định"})[metric.confidence ?? "unavailable"]}`}
            {label === "Tỷ lệ hội thoại" &&
              (metric.conversion_basis === "clicks"
                ? " · trên lượt nhấp"
                : metric.conversion_basis === "reach"
                  ? " · trên số người tiếp cận"
                  : " · chưa rõ mẫu số")}
        </small>
      </div>
      {values ? (
        (["low", "base", "high"] as const).map((k) => (
          <span className={k === "base" ? "font-bold" : ""} key={k}>
            {metricAmount(values[k], metric)}
          </span>
        ))
      ) : (
        <span className="col-span-3 text-slate-700">{metric.value != null
          ? metricAmount(metric.value, metric)
          : [metric.lower_bound != null && `Từ ${metricAmount(metric.lower_bound, metric)}`,
             metric.upper_bound != null && `Tối đa ${metricAmount(metric.upper_bound, metric)}`].filter(Boolean).join(" · ")}</span>
      )}
    </div>
  );
}

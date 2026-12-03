"use client";

import { formatAnalyticsMetric, formatNumeric, translateMissingReasons } from "@/lib/format";
import type { AnalyticsMetric } from "@/types/api";

interface AdDetailMetricRowProps {
  label: string;
  metric: AnalyticsMetric;
}

export function AdDetailMetricRow({ label, metric }: AdDetailMetricRowProps) {
  const unavailableReason =
    metric.status !== "AVAILABLE"
      ? translateMissingReasons(metric.reason_codes, "Chưa đủ dữ liệu nguồn hoặc benchmark")
      : null;
  const classificationLabel =
    metric.classification === "TOOLNET_ESTIMATED"
      ? "Ước tính ToolNet"
      : metric.classification === "SOURCE_REPORTED"
        ? "Từ nguồn"
        : metric.classification === "SOURCE_ESTIMATED"
          ? "Ước tính nguồn"
          : metric.classification === "SIMULATED_BUDGET"
            ? "Giả lập ngân sách"
            : "Chưa đủ dữ liệu";
  return (
    <div className="flex flex-col gap-1 border-b border-zinc-100 py-2.5 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <div>
        <div className="text-xs font-medium text-zinc-900">{label}</div>
        <div className="text-[11px] text-zinc-500">
          {classificationLabel}
          {metric.methodology ? ` • ${metric.methodology}` : ""}
          {unavailableReason ? ` • Lý do: ${unavailableReason}` : ""}
        </div>
      </div>
      <div className="text-right">
        <div className="text-xs font-semibold text-zinc-950 tabular-nums">
          {formatAnalyticsMetric(metric)}
        </div>
        {metric.scenarios && (
          <div className="text-[11px] text-zinc-500 tabular-nums">
            Low {formatNumeric(metric.scenarios.low)} / Base{" "}
            {formatNumeric(metric.scenarios.base)} / High{" "}
            {formatNumeric(metric.scenarios.high)}
          </div>
        )}
      </div>
    </div>
  );
}
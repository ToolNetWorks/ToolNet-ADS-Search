"use client";

import { formatAnalyticsMetric, translateMissingReasons } from "@/lib/format";
import type { AnalyticsMetric } from "@/types/api";

interface AdDetailKpiStatCardProps {
  icon: React.ReactNode;
  iconColor?: string;
  label: string;
  metric: AnalyticsMetric;
  showReason?: boolean;
  className?: string;
}

export function AdDetailKpiStatCard({
  icon,
  iconColor = "text-zinc-500",
  label,
  metric,
  showReason = true,
  className = "",
}: AdDetailKpiStatCardProps) {
  return (
    <div className={`rounded-lg border border-zinc-200 bg-zinc-50 p-3 ${className}`}>
      <div className="flex items-center gap-1 text-[11px] text-zinc-500">
        <span className={iconColor}>{icon}</span> {label}
      </div>
      <div className="mt-1 text-lg font-bold text-zinc-950 tabular-nums">
        {formatAnalyticsMetric(metric)}
      </div>
      {showReason && metric.status !== "AVAILABLE" && (
        <div className="mt-0.5 truncate text-[10px] text-zinc-500">
          {translateMissingReasons(metric.reason_codes)}
        </div>
      )}
    </div>
  );
}
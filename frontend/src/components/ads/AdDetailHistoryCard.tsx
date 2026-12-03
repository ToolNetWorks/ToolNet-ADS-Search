"use client";

import { Activity } from "lucide-react";
import { formatShortDate } from "@/lib/format";
import type { AdvertisementHistory } from "@/types/api";

interface SnapshotTrendChartProps {
  snapshots: AdvertisementHistory["snapshots"];
  metricMode: "impressions" | "creatives";
}

function SnapshotTrendChart({ snapshots, metricMode }: SnapshotTrendChartProps) {
  const numericPoints = snapshots
    .map((pt) => ({
      date: formatShortDate(pt.snapshot_date),
      value:
        metricMode === "impressions"
          ? pt.impressions_max ?? pt.impressions_min
          : pt.creative_count,
    }))
    .filter((item): item is { date: string; value: number } => item.value !== null);

  if (numericPoints.length < 2) {
    return (
      <div className="flex h-44 items-center justify-center rounded-lg border border-zinc-100 bg-zinc-50 text-xs text-zinc-500">
        Chưa đủ mốc snapshot quan sát hợp lệ để vẽ biểu đồ xu hướng (cần tối thiểu 2 ngày snapshot).
      </div>
    );
  }

  const width = 640;
  const height = 180;
  const padX = 36;
  const padY = 20;
  const maxVal = Math.max(...numericPoints.map((p) => p.value), 1);
  const coords = numericPoints.map((p, idx) => {
    const x =
      padX + (idx / Math.max(numericPoints.length - 1, 1)) * (width - padX * 2);
    const y = height - padY - (p.value / maxVal) * (height - padY * 2);
    return { ...p, x, y };
  });
  const pathD = coords
    .map((pt, idx) => `${idx === 0 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
    .join(" ");
  const areaD = `${pathD} L ${coords[coords.length - 1].x.toFixed(1)} ${(height - padY).toFixed(1)} L ${coords[0].x.toFixed(1)} ${(height - padY).toFixed(1)} Z`;

  return (
    <div className="w-full overflow-x-auto">
      <svg viewBox={`0 0 ${width} ${height}`} className="h-48 w-full min-w-[420px]">
        {[0, 0.25, 0.5, 0.75, 1].map((ratio) => {
          const y = height - padY - ratio * (height - padY * 2);
          return (
            <g key={ratio}>
              <line x1={padX} y1={y} x2={width - padX} y2={y} stroke="#e3e8ef" strokeDasharray="2 3" />
              <text x={padX - 6} y={y + 3} textAnchor="end" fontSize="9" fill="#71717a">
                {Math.round(maxVal * ratio).toLocaleString("vi-VN")}
              </text>
            </g>
          );
        })}
        <path d={areaD} fill={metricMode === "impressions" ? "#dbeafe" : "#dcfce7"} />
        <path
          d={pathD}
          fill="none"
          stroke={metricMode === "impressions" ? "#0866ff" : "#16a34a"}
          strokeWidth="2.5"
          strokeLinejoin="round"
        />
        {coords.map((pt, idx) => (
          <g key={`${pt.date}-${idx}`}>
            <circle
              cx={pt.x}
              cy={pt.y}
              r="3.5"
              fill="#ffffff"
              stroke={metricMode === "impressions" ? "#0866ff" : "#16a34a"}
              strokeWidth="1.75"
            />
            {(idx === 0 || idx === coords.length - 1 || idx % Math.ceil(coords.length / 5) === 0) && (
              <text x={pt.x} y={height - 4} textAnchor="middle" fontSize="9" fill="#71717a">
                {pt.date}
              </text>
            )}
          </g>
        ))}
      </svg>
    </div>
  );
}

interface AdDetailHistoryCardProps {
  history: AdvertisementHistory | null;
  historyWindow: "5d" | "7d" | "14d" | "30d";
  chartMetric: "impressions" | "creatives";
  onChangeHistoryWindow: (window: "5d" | "7d" | "14d" | "30d") => void;
  onChangeChartMetric: (metric: "impressions" | "creatives") => void;
  isLoading?: boolean;
}

export function AdDetailHistoryCard({
  history,
  historyWindow,
  chartMetric,
  onChangeHistoryWindow,
  onChangeChartMetric,
  isLoading = false,
}: AdDetailHistoryCardProps) {
  return (
    <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
            <Activity className="h-4 w-4" /> Lịch sử & Hiệu suất quảng cáo
          </h2>
          <p className="text-[11px] text-zinc-500">
            Dữ liệu snapshot thực tế kể từ ngày phát hiện đầu tiên; không nội suy lịch sử trước ngày quét.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-md border border-zinc-200 bg-zinc-50 p-0.5 text-[11px]">
            <button
              type="button"
              onClick={() => onChangeChartMetric("impressions")}
              className={`rounded px-2.5 py-1 font-medium ${
                chartMetric === "impressions" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
              }`}
            >
              Impressions
            </button>
            <button
              type="button"
              onClick={() => onChangeChartMetric("creatives")}
              className={`rounded px-2.5 py-1 font-medium ${
                chartMetric === "creatives" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
              }`}
            >
              Số creative
            </button>
          </div>
          <div className="flex gap-1">
            {(["5d", "7d", "14d", "30d"] as const).map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => onChangeHistoryWindow(w)}
                className={`rounded border px-2 py-1 text-[11px] font-medium ${
                  historyWindow === w
                    ? "border-zinc-950 bg-zinc-950 text-white"
                    : "border-zinc-200 bg-white text-zinc-700"
                }`}
                disabled={isLoading}
              >
                {w}
              </button>
            ))}
          </div>
        </div>
      </div>

      {isLoading ? (
        <div className="flex h-44 items-center justify-center rounded-lg border border-zinc-100 bg-zinc-50 text-xs text-zinc-500">
          Đang tải lịch sử...
        </div>
      ) : (
        <SnapshotTrendChart
          snapshots={history?.snapshots ?? []}
          metricMode={chartMetric}
        />
      )}
    </section>
  );
}
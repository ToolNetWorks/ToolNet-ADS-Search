"use client";

import { Activity } from "lucide-react";
import { formatShortDate } from "@/lib/format";
import type { AdvertisementHistory } from "@/types/api";

interface SnapshotTrendChartProps {
  snapshots: AdvertisementHistory["snapshots"];
  metricMode: "impressions" | "creatives";
}

function SnapshotTrendChart({ snapshots, metricMode }: SnapshotTrendChartProps) {
  // One latest measurement per UTC date and source. A re-scan on the same
  // day is not growth. Only adjacent observed dates are connected below.
  const latest = new Map<string, AdvertisementHistory["snapshots"][number]>();
  for (const point of snapshots) {
    const previous = latest.get(point.snapshot_date);
    if (!previous || Date.parse(point.observed_at) > Date.parse(previous.observed_at)) latest.set(point.snapshot_date, point);
  }
  const numericPoints = [...latest.values()].sort((a, b) => a.snapshot_date.localeCompare(b.snapshot_date))
    .map(pt => ({
      date: formatShortDate(pt.snapshot_date), time: Date.parse(pt.snapshot_date),
      value: metricMode === "impressions" ? pt.impressions_max ?? pt.impressions_min : pt.creative_count,
    }))
    .filter((point): point is { date: string; time: number; value: number } => point.value != null);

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
  const firstTime = numericPoints[0].time;
  const span = numericPoints[numericPoints.length - 1].time - firstTime;
  const coords = numericPoints.map((p) => {
    const x =
      padX + ((p.time - firstTime) / span) * (width - padX * 2);
    const y = height - padY - (p.value / maxVal) * (height - padY * 2);
    return { ...p, x, y };
  });
  const pathD = coords
    .map((pt, idx) => `${idx === 0 || pt.time - coords[idx - 1].time > 86_400_000 ? "M" : "L"} ${pt.x.toFixed(1)} ${pt.y.toFixed(1)}`)
    .join(" ");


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
  const series = new Map<string, AdvertisementHistory["snapshots"]>();
  for (const point of history?.snapshots ?? []) {
    const items = series.get(point.provider) ?? [];
    items.push(point);
    series.set(point.provider, items);
  }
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
        [...series].map(([provider, points]) => <figure key={provider}>
          <figcaption className="text-xs text-zinc-600">Nguồn {provider} · {chartMetric === "creatives" ? "Số creative theo ngày" : "Lượt hiển thị theo ngày"}</figcaption>
          <SnapshotTrendChart snapshots={points} metricMode={chartMetric} />
        </figure>)
      )}
    </section>
  );
}
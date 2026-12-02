"use client";

import React from "react";
import type { ScenarioCalcOutput } from "@/lib/plannerMath";

interface PlannerChartsProps {
  mode: "results_to_budget" | "budget_to_results";
  targetMetric: "impressions" | "reach" | "clicks" | "conversations";
  currency: string;
  conservative: ScenarioCalcOutput;
  base: ScenarioCalcOutput;
  optimistic: ScenarioCalcOutput;
}

function toNum(v: string | number | null | undefined): number {
  if (v === null || v === undefined || v === "") return 0;
  const n = Number(v);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

function fmtShort(n: number, suffix = ""): string {
  if (n <= 0) return "—";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M${suffix}`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}K${suffix}`;
  return `${new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(n)}${suffix}`;
}

export function PlannerCharts({
  mode,
  targetMetric,
  currency,
  conservative,
  base,
  optimistic,
}: PlannerChartsProps) {
  const scenarios = [
    { key: "Conservative", sub: "Cảnh trọng", data: conservative, color: "#f97316", badgeBg: "bg-orange-50 text-orange-700" },
    { key: "Base", sub: "Chuẩn", data: base, color: "#0866FF", badgeBg: "bg-blue-50 text-[#0866FF]" },
    { key: "Optimistic", sub: "Khả quan", data: optimistic, color: "#16a34a", badgeBg: "bg-green-50 text-green-700" },
  ];

  // Budget comparison chart (Goal-Based primarily compares budget needed; Budget-Based compares primary outcome + budget)
  const budgetValues = scenarios.map((s) => toNum(s.data.totalBudget));
  const maxBudget = Math.max(...budgetValues, 1);

  const outcomeField: Record<PlannerChartsProps["targetMetric"], keyof ScenarioCalcOutput> = {
    impressions: "impressions",
    reach: "reach",
    clicks: "clicks",
    conversations: "conversations",
  };
  const outcomeValues = scenarios.map((s) => toNum(s.data[outcomeField[targetMetric]] as string | null));
  const maxOutcome = Math.max(...outcomeValues, 1);

  const funnelStages = [
    { label: "Impressions", val: toNum(base.impressions), color: "#0866FF" },
    { label: "Reach", val: toNum(base.reach), color: "#7c3aed" },
    { label: "Clicks", val: toNum(base.clicks), color: "#16a34a" },
    { label: "Conversations", val: toNum(base.conversations), color: "#f97316" },
  ];
  const maxFunnel = Math.max(...funnelStages.map((s) => s.val), 1);

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      {/* Left Chart: 3-Scenario Comparison */}
      <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-semibold text-[#111827]">
              {mode === "results_to_budget"
                ? `Biểu đồ khoảng ngân sách (${currency})`
                : `Biểu đồ hiệu suất dự kiến (${targetMetric})`}
            </h3>
            <p className="text-[11px] text-[#667085]">
              {mode === "results_to_budget"
                ? "So sánh tổng ngân sách cần thiết giữa 3 kịch bản."
                : "So sánh sản lượng dự kiến với cùng mức ngân sách."}
            </p>
          </div>
          <span className="rounded-full bg-[#eef2f7] px-2.5 py-0.5 text-[10px] font-medium text-[#475467]">
            3 kịch bản
          </span>
        </div>

        <svg
          viewBox="0 0 360 150"
          role="img"
          aria-label="Biểu đồ so sánh 3 kịch bản Conservative Base Optimistic"
          className="h-40 w-full"
        >
          {[0.25, 0.5, 0.75, 1].map((t) => (
            <line
              key={t}
              x1="12"
              y1={120 - t * 92}
              x2="348"
              y2={120 - t * 92}
              stroke="#eef2f7"
              strokeDasharray="3 3"
              strokeWidth="1"
            />
          ))}
          {scenarios.map((s, idx) => {
            const rawVal = mode === "results_to_budget" ? budgetValues[idx] : outcomeValues[idx];
            const denom = mode === "results_to_budget" ? maxBudget : maxOutcome;
            const barHeight = rawVal > 0 ? Math.max(8, Math.round((rawVal / denom) * 90)) : 4;
            const x = 36 + idx * 110;
            const y = 120 - barHeight;
            return (
              <g key={s.key}>
                <rect x={x} y={y} width="68" height={barHeight} rx="6" fill={s.color} opacity={rawVal > 0 ? 0.92 : 0.25} />
                <text
                  x={x + 34}
                  y={y - 6}
                  textAnchor="middle"
                  className="fill-[#111827] text-[10px] font-semibold"
                >
                  {rawVal > 0 ? fmtShort(rawVal, mode === "results_to_budget" ? ` ${currency}` : "") : "N/A"}
                </text>
                <text x={x + 34} y="135" textAnchor="middle" className="fill-[#475467] text-[10px] font-semibold">
                  {s.key}
                </text>
                <text x={x + 34} y="146" textAnchor="middle" className="fill-[#667085] text-[9px]">
                  ({s.sub})
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Right Chart: Funnel Progression (Base Scenario) */}
      <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h3 className="text-xs font-semibold text-[#111827]">Phễu chuyển đổi (Kịch bản Base)</h3>
            <p className="text-[11px] text-[#667085]">
              Impressions → Reach → Clicks → Conversations (CVR trên Reach).
            </p>
          </div>
          <span className="rounded-full bg-blue-50 px-2.5 py-0.5 text-[10px] font-medium text-[#0866FF]">
            Funnel
          </span>
        </div>

        <svg
          viewBox="0 0 360 150"
          role="img"
          aria-label="Biểu đồ phễu chuyển đổi Base"
          className="h-40 w-full"
        >
          {funnelStages.map((stage, idx) => {
            const y = 14 + idx * 33;
            const widthPx = stage.val > 0 ? Math.max(18, Math.round((stage.val / maxFunnel) * 185)) : 12;
            return (
              <g key={stage.label}>
                <text x="4" y={y + 15} className="fill-[#475467] text-[10px] font-medium">
                  {stage.label}
                </text>
                <rect x="92" y={y + 2} width="190" height="18" rx="5" fill="#f5f7fa" />
                <rect
                  x="92"
                  y={y + 2}
                  width={widthPx}
                  height="18"
                  rx="5"
                  fill={stage.color}
                  opacity={stage.val > 0 ? 0.9 : 0.25}
                />
                <text
                  x="354"
                  y={y + 15}
                  textAnchor="end"
                  className="fill-[#111827] text-[10px] font-semibold"
                >
                  {stage.val > 0 ? fmtShort(stage.val) : "Chưa có dữ liệu"}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
    </div>
  );
}

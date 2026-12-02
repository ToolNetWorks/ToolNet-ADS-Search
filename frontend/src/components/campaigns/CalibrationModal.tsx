"use client";

import React, { useState } from "react";
import { AlertTriangle, CheckCircle2, Loader2, SlidersHorizontal, Plus, Trash2 } from "lucide-react";
import { ApiClientError, customerApi } from "@/lib/api";
import type { BenchmarkCalibrationResult, OwnedCampaignObservationInput } from "@/types/api";

interface CalibrationPanelProps {
  currency: string;
  country: string;
  industry: string;
  publisherPlatform: string;
  objective: "reach" | "traffic" | "messages";
  onApplyCalibrated: (calibrated: BenchmarkCalibrationResult) => void;
}

interface RowDraft {
  campaignName: string;
  dateStart: string;
  dateEnd: string;
  spend: string;
  impressions: string;
  reach: string;
  clicks: string;
  conversations: string;
  scopeType: "campaign_aggregate" | "daily_rows";
}

function emptyRow(idx: number): RowDraft {
  return {
    campaignName: `Campaign #${idx}`,
    dateStart: "2026-11-25",
    dateEnd: "2026-11-30",
    spend: "",
    impressions: "",
    reach: "",
    clicks: "",
    conversations: "",
    scopeType: "campaign_aggregate",
  };
}

export function CalibrationPanel({
  currency,
  country,
  industry,
  publisherPlatform,
  objective,
  onApplyCalibrated,
}: CalibrationPanelProps) {
  const [open, setOpen] = useState(false);
  const [rows, setRows] = useState<RowDraft[]>([emptyRow(1)]);
  const [reportedUniqueReach, setReportedUniqueReach] = useState("");
  const [ownershipConfirmed, setOwnershipConfirmed] = useState(true);
  const [reachConsistent, setReachConsistent] = useState(true);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [result, setResult] = useState<BenchmarkCalibrationResult | null>(null);

  const runCalibration = async () => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const observations: OwnedCampaignObservationInput[] = rows.map((r) => ({
        campaign_name: r.campaignName.trim() || null,
        date_start: r.dateStart,
        date_end: r.dateEnd,
        currency,
        spend: r.spend.trim(),
        impressions: Number(r.impressions),
        reach: r.reach.trim() ? Number(r.reach) : null,
        clicks: r.clicks.trim() ? Number(r.clicks) : null,
        conversations: r.conversations.trim() ? Number(r.conversations) : null,
        scope_type: r.scopeType,
      }));
      const res = await customerApi.calibrateBenchmarks({
        currency,
        observations,
        reported_unique_reach: reportedUniqueReach.trim() ? Number(reportedUniqueReach) : null,
        reach_scope_consistent: reachConsistent,
        country: country || null,
        industry: industry || null,
        publisher_platform: publisherPlatform || null,
        objective,
        ownership_confirmed: ownershipConfirmed,
      });
      setResult(res);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Không thể hiệu chỉnh benchmark từ dữ liệu đã nhập.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="rounded-xl border border-[#e3e8ef] bg-white">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-4 py-3 text-left"
      >
        <div className="flex items-center gap-2">
          <SlidersHorizontal className="h-4 w-4 text-[#0866FF]" />
          <div>
            <div className="text-xs font-semibold text-[#111827]">
              Hiệu chỉnh benchmark từ dữ liệu chiến dịch thực tế (3–7+ ngày)
            </div>
            <div className="text-[11px] text-[#667085]">
              Tính có trọng số (ΣSpend / ΣImpressions × 1000). Không cộng Reach từng ngày.
            </div>
          </div>
        </div>
        <span className="rounded-md border border-[#d0d7e2] px-2 py-0.5 text-[11px] font-medium text-[#475467]">
          {open ? "Thu gọn" : "Mở hiệu chỉnh"}
        </span>
      </button>

      {open && (
        <div className="border-t border-[#e3e8ef] p-4 space-y-3">
          <div className="rounded-lg border border-blue-100 bg-blue-50/70 p-2.5 text-[11px] text-[#1e3a8a]">
            Chỉ nhập dữ liệu từ tài khoản quảng cáo bạn sở hữu hoặc có quyền truy cập. Kết quả hiệu chỉnh chỉ áp dụng cho kế hoạch hiện tại (không ghi đè benchmark mặc định toàn hệ thống).
          </div>

          <div className="space-y-2">
            {rows.map((row, idx) => (
              <div key={idx} className="grid gap-2 rounded-lg border border-[#e3e8ef] bg-[#F5F7FA] p-3 sm:grid-cols-4">
                <input
                  type="text"
                  value={row.campaignName}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, campaignName: e.target.value };
                    setRows(next);
                  }}
                  placeholder="Tên chiến dịch"
                  className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
                />
                <input
                  type="date"
                  value={row.dateStart}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, dateStart: e.target.value };
                    setRows(next);
                  }}
                  className="rounded-md border border-[#d0d7e2] bg-white px-2 py-1.5 text-xs"
                />
                <input
                  type="date"
                  value={row.dateEnd}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, dateEnd: e.target.value };
                    setRows(next);
                  }}
                  className="rounded-md border border-[#d0d7e2] bg-white px-2 py-1.5 text-xs"
                />
                <select
                  value={row.scopeType}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = {
                      ...row,
                      scopeType: e.target.value as "campaign_aggregate" | "daily_rows",
                    };
                    setRows(next);
                  }}
                  className="rounded-md border border-[#d0d7e2] bg-white px-2 py-1.5 text-xs"
                >
                  <option value="campaign_aggregate">Tổng hợp chiến dịch</option>
                  <option value="daily_rows">Dữ liệu từng ngày (không cộng Reach)</option>
                </select>
                <input
                  type="text"
                  value={row.spend}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, spend: e.target.value };
                    setRows(next);
                  }}
                  placeholder={`Chi tiêu (${currency})`}
                  className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
                />
                <input
                  type="number"
                  value={row.impressions}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, impressions: e.target.value };
                    setRows(next);
                  }}
                  placeholder="Impressions"
                  className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
                />
                <input
                  type="number"
                  value={row.clicks}
                  onChange={(e) => {
                    const next = [...rows];
                    next[idx] = { ...row, clicks: e.target.value };
                    setRows(next);
                  }}
                  placeholder="Clicks"
                  className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
                />
                <div className="flex gap-1.5">
                  <input
                    type="number"
                    value={row.conversations}
                    onChange={(e) => {
                      const next = [...rows];
                      next[idx] = { ...row, conversations: e.target.value };
                      setRows(next);
                    }}
                    placeholder="Conversations"
                    className="w-full rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
                  />
                  {rows.length > 1 && (
                    <button
                      type="button"
                      onClick={() => setRows(rows.filter((_, i) => i !== idx))}
                      className="rounded-md border border-red-200 bg-red-50 px-2 text-red-600"
                      title="Xóa dòng"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
                {row.scopeType === "campaign_aggregate" && (
                  <input
                    type="number"
                    value={row.reach}
                    onChange={(e) => {
                      const next = [...rows];
                      next[idx] = { ...row, reach: e.target.value };
                      setRows(next);
                    }}
                    placeholder="Unique Reach (cùng cửa sổ)"
                    className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs sm:col-span-2"
                  />
                )}
              </div>
            ))}
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setRows([...rows, emptyRow(rows.length + 1)])}
              className="inline-flex items-center gap-1 rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs font-medium text-[#111827] hover:bg-[#F5F7FA]"
            >
              <Plus className="h-3.5 w-3.5" /> Thêm dòng chiến dịch / ngày
            </button>

            <div className="flex flex-wrap items-center gap-3 text-xs">
              <input
                type="number"
                value={reportedUniqueReach}
                onChange={(e) => setReportedUniqueReach(e.target.value)}
                placeholder="Unique Reach khử trùng toàn kỳ (nếu có)"
                className="w-56 rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1.5 text-xs"
              />
              <label className="inline-flex items-center gap-1.5 text-[11px] text-[#475467]">
                <input
                  type="checkbox"
                  checked={reachConsistent}
                  onChange={(e) => setReachConsistent(e.target.checked)}
                />
                Cùng phạm vi đối tượng
              </label>
              <label className="inline-flex items-center gap-1.5 text-[11px] text-[#475467]">
                <input
                  type="checkbox"
                  checked={ownershipConfirmed}
                  onChange={(e) => setOwnershipConfirmed(e.target.checked)}
                />
                Dữ liệu sở hữu hợp lệ
              </label>
            </div>
          </div>

          {errorMsg && (
            <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
              {errorMsg}
            </div>
          )}

          <button
            type="button"
            disabled={busy || !ownershipConfirmed}
            onClick={() => void runCalibration()}
            className="inline-flex items-center gap-1.5 rounded-lg bg-[#0866FF] px-3.5 py-2 text-xs font-medium text-white hover:bg-[#0758d6] disabled:opacity-50"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <CheckCircle2 className="h-3.5 w-3.5" />}
            Tính benchmark có trọng số
          </button>

          {result && (
            <div className="rounded-lg border border-[#e3e8ef] bg-[#F5F7FA] p-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs font-semibold text-[#111827]">
                  Kết quả hiệu chỉnh ({result.observation_days} ngày • Confidence: {result.confidence_level.toUpperCase()})
                </div>
                <button
                  type="button"
                  onClick={() => onApplyCalibrated(result)}
                  className="rounded-md bg-[#16a34a] px-3 py-1 text-xs font-medium text-white hover:bg-green-700"
                >
                  Áp dụng làm Base đầu vào
                </button>
              </div>
              <div className="grid gap-2 text-xs sm:grid-cols-3">
                {[
                  { label: "Weighted CPM", item: result.cpm },
                  { label: "Frequency", item: result.frequency },
                  { label: "Weighted CTR", item: result.ctr },
                  { label: "CVR (trên Reach)", item: result.conversation_rate },
                  { label: "Weighted CPC", item: result.cpc },
                  { label: "Cost / Conv", item: result.cost_per_conversation },
                ].map(({ label, item }) => (
                  <div key={label} className="rounded-md border border-[#e3e8ef] bg-white p-2">
                    <div className="text-[11px] text-[#667085]">{label}</div>
                    <div className="font-semibold tabular-nums text-[#111827]">
                      {item.value !== null ? `${item.value} ${item.currency ?? ""}` : `UNAVAILABLE (${item.unavailable_reason})`}
                    </div>
                  </div>
                ))}
              </div>
              {result.warnings.length > 0 && (
                <div className="space-y-1 text-[11px] text-amber-800">
                  {result.warnings.map((w) => (
                    <div key={w} className="flex items-start gap-1.5">
                      <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-600" />
                      <span>{w}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import { Loader2, Plus } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { SubscriptionPlanSummary } from "@/types/admin";

export default function AdminPlansPage() {
  const { admin } = useAdminAuth();
  const [plans, setPlans] = useState<SubscriptionPlanSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const [planCode, setPlanCode] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [priceAmount, setPriceAmount] = useState("0");
  const [dailySearch, setDailySearch] = useState("50");
  const [dailyMedia, setDailyMedia] = useState("20");
  const [canAdvanced, setCanAdvanced] = useState(true);
  const [canCampaign, setCanCampaign] = useState(true);
  const [canVideoDl, setCanVideoDl] = useState(true);

  const load = async () => {
    if (!admin) return;
    setBusy(true);
    try {
      setPlans(await adminApi.listPlans());
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [admin]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(null);
    try {
      await adminApi.createPlan({
        plan_code: planCode.trim().toLowerCase(),
        display_name: displayName.trim(),
        price_amount: priceAmount || "0",
        currency: "VND",
        daily_search_limit: dailySearch.trim() === "" ? null : Number(dailySearch),
        daily_media_download_limit: dailyMedia.trim() === "" ? null : Number(dailyMedia),
        can_use_advanced_filters: canAdvanced,
        can_use_competitor_analytics: canAdvanced,
        can_use_campaign_builder: canCampaign,
        can_export_campaign_plan: canCampaign,
        can_download_video: canVideoDl,
      });
      setPlanCode("");
      setDisplayName("");
      setNotice("Đã tạo cấu hình gói mới và ghi nhận Audit.");
      await load();
    } catch (err) {
      setNotice(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Lỗi tạo gói.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Cấu hình Gói dịch vụ & Hạn mức (TASK 16/18)</h1>
          <p className="text-xs text-zinc-500">
            Mọi mức giá, hạn mức tìm kiếm/AI/tải media và quyền tính năng được cấu hình trực tiếp từ DB; để trống hạn mức cho gói Unlimited Fair-Use.
          </p>
        </div>

        <form onSubmit={(e) => void handleCreate(e)} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs">
          <input
            required
            placeholder="Mã gói (vd: free, basic, pro, unlimited)"
            value={planCode}
            onChange={(e) => setPlanCode(e.target.value)}
            className="rounded-lg border border-zinc-300 px-3 py-2 font-mono"
          />
          <input
            required
            placeholder="Tên hiển thị (vd: Pro Monthly)"
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className="rounded-lg border border-zinc-300 px-3 py-2"
          />
          <input
            type="number"
            min={0}
            placeholder="Giá (VND)"
            value={priceAmount}
            onChange={(e) => setPriceAmount(e.target.value)}
            className="rounded-lg border border-zinc-300 px-3 py-2"
          />
          <div className="flex gap-1.5">
            <input
              type="number"
              min={0}
              placeholder="Search/ngày (trống=Fair-use)"
              value={dailySearch}
              onChange={(e) => setDailySearch(e.target.value)}
              className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
            />
            <input
              type="number"
              min={0}
              placeholder="Tải media/ngày"
              value={dailyMedia}
              onChange={(e) => setDailyMedia(e.target.value)}
              className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
            />
          </div>

          <div className="sm:col-span-2 lg:col-span-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap gap-4 text-xs text-zinc-700">
              <label className="inline-flex items-center gap-1.5">
                <input type="checkbox" checked={canAdvanced} onChange={(e) => setCanAdvanced(e.target.checked)} className="accent-zinc-950" />
                Filter nâng cao & Đối thủ
              </label>
              <label className="inline-flex items-center gap-1.5">
                <input type="checkbox" checked={canCampaign} onChange={(e) => setCanCampaign(e.target.checked)} className="accent-zinc-950" />
                Campaign Builder & Export
              </label>
              <label className="inline-flex items-center gap-1.5">
                <input type="checkbox" checked={canVideoDl} onChange={(e) => setCanVideoDl(e.target.checked)} className="accent-zinc-950" />
                Tải Video CDN
              </label>
            </div>
            <button
              type="submit"
              disabled={!admin}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-4 py-2 font-medium text-white hover:bg-zinc-800"
            >
              <Plus className="h-3.5 w-3.5" /> Thêm gói cấu hình
            </button>
          </div>
        </form>
      </div>

      {notice && <div className="rounded-lg bg-zinc-900 px-4 py-2 text-xs text-white">{notice}</div>}

      {busy ? (
        <div className="flex h-36 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải...
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <th className="px-4 py-3">Plan Code</th>
                <th className="px-4 py-3">Giá</th>
                <th className="px-4 py-3">Search / Media ngày</th>
                <th className="px-4 py-3">Quyền tính năng</th>
                <th className="px-4 py-3">Fair-use RPM</th>
              </tr>
            </thead>
            <tbody>
              {plans.map((p) => (
                <tr key={p.plan_id} className="border-b border-zinc-100 last:border-0">
                  <td className="px-4 py-3">
                    <div className="font-mono font-semibold text-zinc-950">{p.plan_code}</div>
                    <div className="text-[11px] text-zinc-500">{p.display_name}</div>
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    {new Intl.NumberFormat("vi-VN").format(Number(p.price_amount))} {p.currency}
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    {p.daily_search_limit ?? "Unlimited"} / {p.daily_media_download_limit ?? "Unlimited"}
                  </td>
                  <td className="px-4 py-3 text-[11px] text-zinc-700">
                    {[
                      p.can_use_advanced_filters && "Filters",
                      p.can_use_competitor_analytics && "Competitors",
                      p.can_use_campaign_builder && "Campaign",
                      p.can_download_video && "VideoDL",
                    ]
                      .filter(Boolean)
                      .join(", ") || "Cơ bản"}
                  </td>
                  <td className="px-4 py-3 tabular-nums">{p.fair_use_rpm}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

"use client";

import React, { Suspense, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import { Download, Layers, Loader2, Save, Trash2 } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { ALL_META_PLATFORMS, formatAnalyticsMetric } from "@/lib/format";
import type { CampaignDraft, MetaPlatformId } from "@/types/api";

function CampaignsContent() {
  const { authenticated, subscription } = useAuth();
  const searchParams = useSearchParams();
  const sourceLibraryId = searchParams.get("libraryId");
  const sourcePlatform = searchParams.get("platform") ?? "meta";

  const [drafts, setDrafts] = useState<CampaignDraft[]>([]);
  const [previewPlan, setPreviewPlan] = useState<CampaignDraft["plan"] | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Builder inputs
  const [planName, setPlanName] = useState(
    sourceLibraryId ? `Kế hoạch từ ADS ${sourceLibraryId}` : "Chiến dịch thử nghiệm sản phẩm",
  );
  const [productName, setProductName] = useState("");
  const [objective, setObjective] = useState<"reach" | "traffic" | "messages">("traffic");
  const [budgetMode, setBudgetMode] = useState<"results_to_budget" | "budget_to_results">("results_to_budget");
  const [targetMetric, setTargetMetric] = useState<"reach" | "impressions" | "clicks" | "conversations">("clicks");
  const [targetResults, setTargetResults] = useState("1000");
  const [totalBudget, setTotalBudget] = useState("500");
  const [durationDays, setDurationDays] = useState("14");
  const [currency, setCurrency] = useState("USD");
  const [selectedPlatforms, setSelectedPlatforms] = useState<MetaPlatformId[]>(["facebook", "instagram"]);

  const [cpmOverride, setCpmOverride] = useState("5.00");
  const [ctrOverride, setCtrOverride] = useState("0.015");
  const [convRateOverride, setConvRateOverride] = useState("0.10");

  const canUseBuilder = subscription?.plan.can_use_campaign_builder ?? false;

  const refreshDrafts = async () => {
    if (!authenticated) return;
    try {
      const list = await customerApi.listCampaignDrafts();
      setDrafts(list);
    } catch {
      // Ignore if plan restricts drafts
    }
  };

  useEffect(() => {
    void refreshDrafts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  const handleBuildPlan = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!authenticated) return;
    setBusy(true);
    setErrorMsg(null);

    const planInput: Record<string, unknown> = {
      plan_name: planName.trim() || "Campaign Plan",
      objective,
      country_code: "VN",
      publisher_platforms: selectedPlatforms.length ? selectedPlatforms : ["facebook"],
      currency,
      campaign_duration_days: Number(durationDays) || 14,
      budget_mode: budgetMode,
      target_metric: targetMetric,
      ...(budgetMode === "results_to_budget"
        ? { target_results: Number(targetResults) || 100 }
        : { total_budget: Number(totalBudget) || 100 }),
      manual_assumptions: {
        currency,
        cpm_base: cpmOverride || "5.00",
        ctr_base: ctrOverride || "0.015",
        conversation_rate_base: convRateOverride || "0.10",
      },
      assumption_strategy: "fallback",
    };

    try {
      const built = sourceLibraryId
        ? await customerApi.buildPlanFromAd({
            platform: sourcePlatform,
            library_id: sourceLibraryId,
            plan_input: planInput,
          })
        : await customerApi.buildPlanFromProduct({
            product_input: {
              product_name: productName.trim() || planName.trim(),
            },
            plan_input: planInput,
          });
      setPreviewPlan(built);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể dựng kế hoạch.",
      );
    } finally {
      setBusy(false);
    }
  };

  const handleSaveDraft = async () => {
    if (!previewPlan) return;
    setBusy(true);
    try {
      await customerApi.createCampaignDraft(previewPlan);
      await refreshDrafts();
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Lỗi lưu draft.");
    } finally {
      setBusy(false);
    }
  };

  const handleExport = async (draftId: string, format: "json" | "csv") => {
    try {
      const exp = await customerApi.exportCampaignDraft(draftId, format);
      const blob = new Blob([exp.content], { type: exp.content_type });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = exp.filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể xuất file.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Campaign Builder & Budget Planner (TASK 13)</h1>
          <p className="text-xs text-zinc-500">
            Tái sử dụng công thức Low/Base/High TASK 11.1; ngân sách là dự toán mô phỏng, không sao chép targeting/budget riêng tư của đối thủ và không tự chạy quảng cáo.
          </p>
        </div>

        {authenticated && !canUseBuilder && (
          <div className="rounded-lg border border-zinc-300 bg-zinc-50 p-3 text-xs text-zinc-800">
            Gói hiện tại chưa mở khóa Campaign Builder. Vui lòng nâng cấp tại mục Tài khoản & Gói dịch vụ.
          </div>
        )}

        <form onSubmit={(e) => void handleBuildPlan(e)} className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Tên chiến dịch</label>
            <input
              type="text"
              value={planName}
              onChange={(e) => setPlanName(e.target.value)}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
            />
          </div>
          {!sourceLibraryId && (
            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-700">Tên sản phẩm</label>
              <input
                type="text"
                value={productName}
                onChange={(e) => setProductName(e.target.value)}
                placeholder="VD: Bình giữ nhiệt inox"
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              />
            </div>
          )}
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Mục tiêu chiến dịch</label>
            <select
              value={objective}
              onChange={(e) => setObjective(e.target.value as "reach" | "traffic" | "messages")}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
            >
              <option value="reach">Reach (Nhận diện)</option>
              <option value="traffic">Traffic (Lưu lượng)</option>
              <option value="messages">Messages (Tin nhắn)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Chế độ Budget Planner</label>
            <select
              value={budgetMode}
              onChange={(e) => setBudgetMode(e.target.value as "results_to_budget" | "budget_to_results")}
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
            >
              <option value="results_to_budget">A. Nhập kết quả mong muốn → Tính ngân sách</option>
              <option value="budget_to_results">B. Nhập ngân sách → Dự báo kết quả</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Chỉ số mục tiêu</label>
            <select
              value={targetMetric}
              onChange={(e) =>
                setTargetMetric(e.target.value as "reach" | "impressions" | "clicks" | "conversations")
              }
              className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
            >
              <option value="reach">Reach</option>
              <option value="impressions">Impressions</option>
              <option value="clicks">Clicks</option>
              <option value="conversations">Conversations</option>
            </select>
          </div>
          {budgetMode === "results_to_budget" ? (
            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-700">Số kết quả mục tiêu</label>
              <input
                type="number"
                min={1}
                value={targetResults}
                onChange={(e) => setTargetResults(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              />
            </div>
          ) : (
            <div>
              <label className="mb-1 block text-xs font-medium text-zinc-700">Tổng ngân sách ({currency})</label>
              <input
                type="number"
                min={1}
                value={totalBudget}
                onChange={(e) => setTotalBudget(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              />
            </div>
          )}

          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Số ngày / Tiền tệ</label>
            <div className="flex gap-2">
              <input
                type="number"
                min={1}
                value={durationDays}
                onChange={(e) => setDurationDays(e.target.value)}
                className="w-1/2 rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              />
              <select
                value={currency}
                onChange={(e) => setCurrency(e.target.value)}
                className="w-1/2 rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              >
                <option value="USD">USD</option>
                <option value="VND">VND</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-zinc-700">Giả định CPM / CTR (User Assumption)</label>
            <div className="flex gap-2">
              <input
                type="text"
                value={cpmOverride}
                onChange={(e) => setCpmOverride(e.target.value)}
                placeholder="CPM"
                className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2 text-xs"
              />
              <input
                type="text"
                value={ctrOverride}
                onChange={(e) => setCtrOverride(e.target.value)}
                placeholder="CTR"
                className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2 text-xs"
              />
              <input
                type="text"
                value={convRateOverride}
                onChange={(e) => setConvRateOverride(e.target.value)}
                placeholder="Conv"
                className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2 text-xs"
              />
            </div>
          </div>

          <div className="sm:col-span-2 lg:col-span-3 flex flex-wrap items-center justify-between gap-3 border-t border-zinc-100 pt-3">
            <div className="flex flex-wrap gap-1.5">
              {ALL_META_PLATFORMS.map((p) => {
                const active = selectedPlatforms.includes(p.id);
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() =>
                      setSelectedPlatforms((prev) =>
                        prev.includes(p.id) ? prev.filter((x) => x !== p.id) : [...prev, p.id],
                      )
                    }
                    className={`rounded border px-2 py-1 text-[11px] font-medium ${
                      active ? "border-zinc-900 bg-zinc-900 text-white" : "border-zinc-200 bg-white text-zinc-700"
                    }`}
                  >
                    {p.label}
                  </button>
                );
              })}
            </div>
            <button
              type="submit"
              disabled={busy || !authenticated}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-5 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
            >
              {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Layers className="h-3.5 w-3.5" />}
              Tính toán & Tạo kế hoạch
            </button>
          </div>
        </form>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {previewPlan && (
        <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-semibold text-zinc-950">{previewPlan.plan_name}</h2>
              <div className="text-xs text-zinc-500">
                {previewPlan.objective.toUpperCase()} • {previewPlan.campaign_duration_days} ngày •{" "}
                {previewPlan.publisher_platforms.join(", ")}
              </div>
            </div>
            <button
              type="button"
              onClick={() => void handleSaveDraft()}
              disabled={busy}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800"
            >
              <Save className="h-3.5 w-3.5" /> Lưu Draft
            </button>
          </div>

          <div className="grid gap-3 sm:grid-cols-3 text-xs tabular-nums">
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Tổng ngân sách dự kiến</div>
              <div className="mt-1 font-semibold">{formatAnalyticsMetric(previewPlan.total_budget)}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Ngân sách trung bình / ngày</div>
              <div className="mt-1 font-semibold">{formatAnalyticsMetric(previewPlan.daily_budget)}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Kết quả dự báo ({previewPlan.target_metric})</div>
              <div className="mt-1 font-semibold">
                {formatAnalyticsMetric(previewPlan.budget_plan.expected_results)}
              </div>
            </div>
          </div>

          <div className="space-y-2">
            <div className="text-xs font-semibold text-zinc-700">Cấu trúc nhóm quảng cáo đề xuất</div>
            {previewPlan.ad_group_templates.map((grp) => (
              <div key={grp.group_key} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 px-3 py-2 text-xs">
                <div>
                  <span className="font-semibold text-zinc-900">{grp.name}</span>{" "}
                  <span className="text-zinc-500">({grp.role} • {grp.allocation_percent}%)</span>
                </div>
                <div className="tabular-nums font-medium text-zinc-800">
                  {formatAnalyticsMetric(grp.allocated_total_budget)}
                </div>
              </div>
            ))}
          </div>

          <div className="text-[11px] text-zinc-500">{previewPlan.disclaimer}</div>
        </section>
      )}

      {/* Saved Drafts */}
      <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
        <h2 className="text-sm font-semibold text-zinc-950">Drafts đã lưu ({drafts.length})</h2>
        {drafts.length > 0 ? (
          <div className="space-y-2">
            {drafts.map((d) => (
              <div key={d.draft_id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-200 p-3 text-xs">
                <div>
                  <div className="font-semibold text-zinc-950">{d.plan.plan_name}</div>
                  <div className="text-zinc-500">
                    v{d.version} • {d.status} • {d.plan.objective} •{" "}
                    {formatAnalyticsMetric(d.plan.total_budget)}
                  </div>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => void handleExport(d.draft_id, "json")}
                    className="inline-flex items-center gap-1 rounded border border-zinc-300 bg-white px-2.5 py-1 hover:bg-zinc-50"
                  >
                    <Download className="h-3.5 w-3.5" /> JSON
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleExport(d.draft_id, "csv")}
                    className="inline-flex items-center gap-1 rounded border border-zinc-300 bg-white px-2.5 py-1 hover:bg-zinc-50"
                  >
                    <Download className="h-3.5 w-3.5" /> CSV
                  </button>
                  <button
                    type="button"
                    onClick={() => void customerApi.deleteCampaignDraft(d.draft_id).then(refreshDrafts)}
                    className="rounded border border-zinc-200 p-1 text-zinc-500 hover:text-zinc-950"
                    title="Xóa draft"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <div className="text-xs text-zinc-500">Chưa có Campaign Draft nào được lưu.</div>
        )}
      </section>
    </div>
  );
}

export default function CampaignsPage() {
  return (
    <Suspense fallback={<div className="p-8 text-xs text-zinc-500">Đang tải...</div>}>
      <CampaignsContent />
    </Suspense>
  );
}

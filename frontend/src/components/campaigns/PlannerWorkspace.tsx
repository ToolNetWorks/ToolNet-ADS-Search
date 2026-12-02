"use client";

import React, { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  BarChart3,
  CheckCircle2,
  Copy,
  Database,
  Download,
  Info,
  Layers,
  Loader2,
  RefreshCw,
  Save,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import { CalibrationPanel } from "@/components/campaigns/CalibrationModal";
import { PlannerCharts } from "@/components/campaigns/PlannerCharts";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { formatNumeric } from "@/lib/format";
import {
  calculateInstantPlanner,
  type PlannerGoalMetric,
  type PlannerMode,
  type ScenarioTripletInput,
} from "@/lib/plannerMath";
import type {
  BenchmarkCalibrationResult,
  BenchmarkIntelligenceClassification,
  BenchmarkSnapshotParameter,
  CampaignDraft,
  CampaignPlan,
  ConfidenceLevel,
  LocalSearchAd,
} from "@/types/api";

const CLASSIFICATION_STYLES: Record<
  BenchmarkIntelligenceClassification,
  { label: string; cls: string }
> = {
  OBSERVED: { label: "OBSERVED", cls: "border-green-200 bg-green-50 text-green-700" },
  ADMIN_CONFIGURED: { label: "ADMIN_CONFIGURED", cls: "border-blue-200 bg-blue-50 text-[#0866FF]" },
  USER_PROVIDED: { label: "USER_PROVIDED", cls: "border-purple-200 bg-purple-50 text-purple-700" },
  ESTIMATED: { label: "ESTIMATED", cls: "border-amber-200 bg-amber-50 text-amber-700" },
  UNAVAILABLE: { label: "UNAVAILABLE", cls: "border-zinc-200 bg-zinc-100 text-zinc-600" },
};

const CONFIDENCE_LABELS: Record<ConfidenceLevel, string> = {
  high: "Cao (High)",
  medium: "Trung bình (Medium)",
  low: "Thấp (Low)",
  unavailable: "Chưa đủ dữ liệu",
};

function fmtMetricVal(val: string | number | null | undefined, currency?: string): string {
  if (val === null || val === undefined || val === "") return "Chưa có dữ liệu";
  return `${formatNumeric(val)}${currency ? ` ${currency}` : ""}`;
}

function fmtPercentHint(val: string): string {
  const num = Number(val);
  if (!val.trim() || !Number.isFinite(num) || num <= 0) return "";
  return `≈ ${(num * 100).toFixed(2)}%`;
}

function tripletFromInput(cons: string, base: string, opt: string): ScenarioTripletInput {
  const cleanBase = base.trim();
  return {
    conservative: cons.trim() || cleanBase,
    base: cleanBase,
    optimistic: opt.trim() || cleanBase,
  };
}

function toScenarioPayload(
  triplet: ScenarioTripletInput,
  isRate: boolean,
): { low: string; base: string; high: string } | null {
  const c = triplet.conservative.trim();
  const b = triplet.base.trim();
  const o = triplet.optimistic.trim();
  if (!b) return null;
  if (!c && !o) return { low: b, base: b, high: b };
  const cons = c || b;
  const opt = o || b;
  // Normalize ordering low <= base <= high cleanly for backend ScenarioValues contract
  const nCons = Number(cons);
  const nBase = Number(b);
  const nOpt = Number(opt);
  if (!Number.isFinite(nCons) || !Number.isFinite(nBase) || !Number.isFinite(nOpt)) return null;
  if (isRate) {
    // Rate: conservative <= base <= optimistic
    if (nCons <= nBase && nBase <= nOpt) return { low: cons, base: b, high: opt };
    return {
      low: String(Math.min(nCons, nBase, nOpt)),
      base: b,
      high: String(Math.max(nCons, nBase, nOpt)),
    };
  }
  // Cost/Freq: optimistic <= base <= conservative
  if (nOpt <= nBase && nBase <= nCons) return { low: opt, base: b, high: cons };
  return {
    low: String(Math.min(nCons, nBase, nOpt)),
    base: b,
    high: String(Math.max(nCons, nBase, nOpt)),
  };
}

export function PlannerWorkspace() {
  const { authenticated } = useAuth();
  const params = useSearchParams();
  const initialLibraryId = params.get("libraryId");
  const initialPlatform = params.get("platform") || "meta";
  const initialCountry = params.get("country") || "VN";
  const initialIndustry = params.get("industry") || "";
  const initialFormat = (params.get("format") || "image") as "image" | "video" | "carousel" | "mixed";
  const initialPubs = params.get("pubs") || "facebook";

  // Form inputs (instant client recalculation with 0ms latency)
  const [planName, setPlanName] = useState("Kế hoạch ngân sách V2");
  const [mode, setMode] = useState<PlannerMode>("results_to_budget");
  const [objective, setObjective] = useState<"reach" | "traffic" | "messages">("messages");
  const [targetMetric, setTargetMetric] = useState<PlannerGoalMetric>("conversations");
  const [budgetInputType, setBudgetInputType] = useState<"total" | "daily">("total");
  const [targetResults, setTargetResults] = useState("200");
  const [totalBudget, setTotalBudget] = useState("1500000");
  const [dailyBudget, setDailyBudget] = useState("150000");
  const [days, setDays] = useState("10");
  const [country, setCountry] = useState(initialCountry);
  const [industry, setIndustry] = useState(initialIndustry);
  const [platform, setPlatform] = useState(initialPlatform);
  const [publisherPlatform, setPublisherPlatform] = useState(initialPubs);
  const [creativeFormat, setCreativeFormat] = useState<"image" | "video" | "carousel" | "mixed">(
    ["image", "video", "carousel", "mixed"].includes(initialFormat) ? initialFormat : "image",
  );
  const [currency, setCurrency] = useState("VND");

  // Benchmark / assumption bounds (base required when not using registry; cons/opt optional)
  const [showScenarioBounds, setShowScenarioBounds] = useState(false);
  const [cpmBase, setCpmBase] = useState("40000");
  const [cpmCons, setCpmCons] = useState("");
  const [cpmOpt, setCpmOpt] = useState("");
  const [freqBase, setFreqBase] = useState("1.5");
  const [freqCons, setFreqCons] = useState("");
  const [freqOpt, setFreqOpt] = useState("");
  const [ctrBase, setCtrBase] = useState("");
  const [ctrCons, setCtrCons] = useState("");
  const [ctrOpt, setCtrOpt] = useState("");
  const [cvrBase, setCvrBase] = useState("0.008");
  const [cvrCons, setCvrCons] = useState("");
  const [cvrOpt, setCvrOpt] = useState("");
  const [productName, setProductName] = useState("");
  const [editableHeadline, setEditableHeadline] = useState("");
  const [editableBody, setEditableBody] = useState("");
  const [editableCta, setEditableCta] = useState("");
  const [landingUrl, setLandingUrl] = useState("");

  // Server sync / Registry intelligence / Saved drafts state
  const [sourceAd, setSourceAd] = useState<LocalSearchAd | null>(null);
  const [suggestedMap, setSuggestedMap] = useState<Record<string, BenchmarkSnapshotParameter>>({});
  const [assumptionStrategy, setAssumptionStrategy] = useState<"fallback" | "override">("override");
  const [activePlan, setActivePlan] = useState<CampaignPlan | null>(null);
  const [drafts, setDrafts] = useState<CampaignDraft[]>([]);
  const [loadingDrafts, setLoadingDrafts] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Instant 0ms deterministic calculation on any input change (never calls AI or Gateway!)
  const instantOutput = useMemo(
    () =>
      calculateInstantPlanner({
        mode,
        targetMetric,
        budgetInputType,
        targetResults,
        totalBudget,
        dailyBudget,
        days,
        currency,
        cpm: tripletFromInput(cpmCons, cpmBase, cpmOpt),
        frequency: tripletFromInput(freqCons, freqBase, freqOpt),
        ctr: tripletFromInput(ctrCons, ctrBase, ctrOpt),
        cvr: tripletFromInput(cvrCons, cvrBase, cvrOpt),
      }),
    [
      mode,
      targetMetric,
      budgetInputType,
      targetResults,
      totalBudget,
      dailyBudget,
      days,
      currency,
      cpmCons,
      cpmBase,
      cpmOpt,
      freqCons,
      freqBase,
      freqOpt,
      ctrCons,
      ctrBase,
      ctrOpt,
      cvrCons,
      cvrBase,
      cvrOpt,
    ],
  );

  // Load saved drafts + optional ADS Detail handoff when authenticated
  useEffect(() => {
    if (!authenticated) return;
    setLoadingDrafts(true);
    customerApi
      .listCampaignDrafts()
      .then((list) => setDrafts(list))
      .catch(() => {})
      .finally(() => setLoadingDrafts(false));
  }, [authenticated]);

  useEffect(() => {
    if (!authenticated || !initialLibraryId) return;
    let active = true;
    customerApi
      .getAdDetail(initialLibraryId, initialPlatform)
      .then((ad) => {
        if (!active) return;
        setSourceAd(ad);
        const targetCountry = ad.country_code || country || "VN";
        const targetIndustry = ad.category || "";
        const targetPub = ad.publisher_platforms[0] || publisherPlatform || "facebook";
        if (ad.country_code) setCountry(ad.country_code);
        if (ad.category) setIndustry(ad.category);
        if (ad.platform) setPlatform(ad.platform);
        if (ad.publisher_platforms.length > 0) {
          setPublisherPlatform(ad.publisher_platforms[0]);
        }
        const mediaTypes = new Set(ad.media.map((m) => m.type));
        let fmt: "image" | "video" | "carousel" | "mixed" = "image";
        if (mediaTypes.has("video") && mediaTypes.has("image")) fmt = "mixed";
        else if (mediaTypes.has("video")) fmt = "video";
        else if (ad.media.length > 1) fmt = "carousel";
        setCreativeFormat(fmt);

        if (ad.title) setEditableHeadline(ad.title);
        if (ad.body) setEditableBody(ad.body);
        if (ad.cta_text) setEditableCta(ad.cta_text);
        if (ad.landing_url) setLandingUrl(ad.landing_url);
        if (ad.page_name || ad.title) {
          setProductName(ad.title || ad.page_name || "Sản phẩm từ quảng cáo tham chiếu");
        }
        setStatusNotice(
          `Đã chuyển thông tin công khai từ ADS ${ad.library_id}. Hệ thống không sao chép ngân sách hay cấu hình riêng tư của đối thủ.`,
        );
        return customerApi
          .suggestBenchmarks({
            country_code: targetCountry,
            platform: ad.platform || "meta",
            publisher_platform: targetPub,
            industry: targetIndustry || null,
            objective,
            currency,
            creative_format: fmt,
          })
          .then((bmRes) => {
            if (!active) return;
            setSuggestedMap(bmRes.benchmarks);
          })
          .catch(() => null);
      })
      .catch(() => null);
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated, initialLibraryId, initialPlatform]);

  const handleFetchBenchmarkSuggestions = async () => {
    if (!authenticated) {
      setErrorMsg("Vui lòng đăng nhập để truy vấn Admin Benchmark Registry.");
      return;
    }
    setBusyAction("suggest");
    setErrorMsg(null);
    setStatusNotice(null);
    try {
      const res = await customerApi.suggestBenchmarks({
        country_code: country || "VN",
        platform,
        publisher_platform: publisherPlatform || null,
        industry: industry.trim() || null,
        objective,
        currency,
        creative_format: creativeFormat,
      });
      setSuggestedMap(res.benchmarks);
      let loadedCount = 0;
      const cpmBm = res.benchmarks.cpm;
      if (cpmBm && cpmBm.classification !== "UNAVAILABLE" && cpmBm.base_value !== null) {
        setCpmBase(String(cpmBm.base_value));
        setCpmCons(cpmBm.conservative_value !== null ? String(cpmBm.conservative_value) : "");
        setCpmOpt(cpmBm.optimistic_value !== null ? String(cpmBm.optimistic_value) : "");
        loadedCount += 1;
      }
      const freqBm = res.benchmarks.frequency;
      if (freqBm && freqBm.classification !== "UNAVAILABLE" && freqBm.base_value !== null) {
        setFreqBase(String(freqBm.base_value));
        setFreqCons(freqBm.conservative_value !== null ? String(freqBm.conservative_value) : "");
        setFreqOpt(freqBm.optimistic_value !== null ? String(freqBm.optimistic_value) : "");
        loadedCount += 1;
      }
      const ctrBm = res.benchmarks.ctr;
      if (ctrBm && ctrBm.classification !== "UNAVAILABLE" && ctrBm.base_value !== null) {
        setCtrBase(String(ctrBm.base_value));
        setCtrCons(ctrBm.conservative_value !== null ? String(ctrBm.conservative_value) : "");
        setCtrOpt(ctrBm.optimistic_value !== null ? String(ctrBm.optimistic_value) : "");
        loadedCount += 1;
      }
      const cvrBm = res.benchmarks.conversation_rate;
      if (cvrBm && cvrBm.classification !== "UNAVAILABLE" && cvrBm.base_value !== null) {
        setCvrBase(String(cvrBm.base_value));
        setCvrCons(cvrBm.conservative_value !== null ? String(cvrBm.conservative_value) : "");
        setCvrOpt(cvrBm.optimistic_value !== null ? String(cvrBm.optimistic_value) : "");
        loadedCount += 1;
      }
      if (loadedCount > 0) {
        setShowScenarioBounds(true);
        setAssumptionStrategy("fallback");
        setStatusNotice(`Đã nạp ${loadedCount} benchmark đã xác minh từ Registry (${res.geographic_scope}).`);
      } else {
        setStatusNotice(
          `Không tìm thấy benchmark đã xác minh cho bộ lọc ${res.geographic_scope} / ${industry || "chung"}. Hệ thống không tự sinh số liệu giả.`,
        );
      }
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể tra cứu Benchmark Registry.");
    } finally {
      setBusyAction(null);
    }
  };

  const applyCalibratedMetrics = (cal: BenchmarkCalibrationResult) => {
    if (cal.cpm.value !== null) setCpmBase(String(cal.cpm.value));
    if (cal.frequency.value !== null) setFreqBase(String(cal.frequency.value));
    if (cal.ctr.value !== null) setCtrBase(String(cal.ctr.value));
    if (cal.conversation_rate.value !== null) setCvrBase(String(cal.conversation_rate.value));
    setCpmCons("");
    setCpmOpt("");
    setFreqCons("");
    setFreqOpt("");
    setCtrCons("");
    setCtrOpt("");
    setCvrCons("");
    setCvrOpt("");
    setAssumptionStrategy("override");
    setStatusNotice(
      `Đã áp dụng chỉ số hiệu chỉnh có trọng số (${cal.observation_days} ngày, Confidence: ${cal.confidence_level}) làm giả định Base.`,
    );
  };

  const buildPlanPayload = () => {
    const manual: Record<string, unknown> = { currency };
    const cpmSc = toScenarioPayload(tripletFromInput(cpmCons, cpmBase, cpmOpt), false);
    const freqSc = toScenarioPayload(tripletFromInput(freqCons, freqBase, freqOpt), false);
    const ctrSc = toScenarioPayload(tripletFromInput(ctrCons, ctrBase, ctrOpt), true);
    const cvrSc = toScenarioPayload(tripletFromInput(cvrCons, cvrBase, cvrOpt), true);
    if (cpmSc) manual.cpm = cpmSc;
    if (freqSc) manual.frequency = freqSc;
    if (ctrSc) manual.ctr = ctrSc;
    if (cvrSc) manual.conversation_rate = cvrSc;

    const hasManual = Object.keys(manual).length > 1;
    return {
      plan_name: planName.trim() || "Kế hoạch ngân sách V2",
      objective,
      country_code: country || "VN",
      platform,
      publisher_platforms: [publisherPlatform || "facebook"],
      currency,
      creative_format: creativeFormat,
      industry: industry.trim() || null,
      ad_objective_label: objective,
      campaign_duration_days: Number(days),
      budget_mode: mode,
      target_metric: targetMetric,
      target_results: mode === "results_to_budget" ? Number(targetResults) : null,
      total_budget:
        mode === "budget_to_results" && budgetInputType === "total" ? totalBudget.trim() : null,
      daily_budget:
        mode === "budget_to_results" && budgetInputType === "daily" ? dailyBudget.trim() : null,
      budget_input_type: budgetInputType,
      manual_assumptions: hasManual ? manual : null,
      assumption_strategy: assumptionStrategy,
      editable_copy: {
        headline: editableHeadline.trim() || null,
        primary_text: editableBody.trim() || null,
        cta_text: editableCta.trim() || null,
        landing_url: landingUrl.trim() || null,
      },
    };
  };

  const handleBuildAndSaveDraft = async () => {
    if (!authenticated) {
      setErrorMsg("Đăng nhập để lưu kế hoạch vào tài khoản và kiểm tra Benchmark Registry.");
      return;
    }
    if (instantOutput.validationErrors.length > 0) {
      setErrorMsg(instantOutput.validationErrors[0]);
      return;
    }
    setBusyAction("save");
    setErrorMsg(null);
    setStatusNotice(null);
    try {
      const planInput = buildPlanPayload();
      const plan = sourceAd
        ? await customerApi.buildPlanFromAd({
            platform: sourceAd.platform,
            library_id: sourceAd.library_id,
            advertisement_id: sourceAd.advertisement_id ?? null,
            plan_input: planInput,
          })
        : await customerApi.buildPlanFromProduct({
            product_input: {
              product_name: productName.trim() || planName.trim() || "Sản phẩm chiến dịch",
              category: industry.trim() || null,
              currency,
              landing_url: landingUrl.trim() || null,
            },
            plan_input: planInput,
          });
      setActivePlan(plan);
      const saved = await customerApi.createCampaignDraft(plan);
      setDrafts((prev) => [saved, ...prev]);
      setStatusNotice(
        `Đã lưu nháp "${saved.plan.plan_name}" (v${saved.version}) cùng snapshot benchmark & phiên bản công thức ${saved.plan.formula_version ?? "v2"}.`,
      );
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Không thể tính toán/lưu kế hoạch lên máy chủ.",
      );
    } finally {
      setBusyAction(null);
    }
  };

  const loadDraftIntoWorkspace = (draft: CampaignDraft) => {
    const p = draft.plan;
    setActivePlan(p);
    setPlanName(p.plan_name);
    setObjective(p.objective);
    setMode(p.budget_mode);
    setTargetMetric(p.target_metric);
    setCurrency(p.currency);
    setDays(String(p.campaign_duration_days));
    if (p.country_code) setCountry(p.country_code);
    if (p.publisher_platforms[0]) setPublisherPlatform(p.publisher_platforms[0]);
    if (p.target_results) setTargetResults(String(p.target_results));
    if (p.daily_budget_input) {
      setBudgetInputType("daily");
      setDailyBudget(String(p.daily_budget_input));
    } else if (p.total_budget_input) {
      setBudgetInputType("total");
      setTotalBudget(String(p.total_budget_input));
    }
    const snap = p.benchmark_snapshot ?? p.budget_plan.benchmark_snapshot ?? [];
    for (const s of snap) {
      if (s.parameter_name === "cpm" && s.base_value !== null) {
        setCpmBase(String(s.base_value));
        setCpmCons(s.conservative_value !== null ? String(s.conservative_value) : "");
        setCpmOpt(s.optimistic_value !== null ? String(s.optimistic_value) : "");
      } else if (s.parameter_name === "frequency" && s.base_value !== null) {
        setFreqBase(String(s.base_value));
        setFreqCons(s.conservative_value !== null ? String(s.conservative_value) : "");
        setFreqOpt(s.optimistic_value !== null ? String(s.optimistic_value) : "");
      } else if (s.parameter_name === "ctr" && s.base_value !== null) {
        setCtrBase(String(s.base_value));
        setCtrCons(s.conservative_value !== null ? String(s.conservative_value) : "");
        setCtrOpt(s.optimistic_value !== null ? String(s.optimistic_value) : "");
      } else if (s.parameter_name === "conversation_rate" && s.base_value !== null) {
        setCvrBase(String(s.base_value));
        setCvrCons(s.conservative_value !== null ? String(s.conservative_value) : "");
        setCvrOpt(s.optimistic_value !== null ? String(s.optimistic_value) : "");
      }
    }
    setStatusNotice(`Đã nạp nháp "${p.plan_name}" (v${draft.version}) cùng snapshot benchmark đã lưu.`);
  };

  const handleReproduceDraft = async (draftId: string) => {
    setBusyAction(`reproduce:${draftId}`);
    setErrorMsg(null);
    try {
      const reproduced = await customerApi.reproduceCampaignDraft(draftId);
      setActivePlan(reproduced.plan);
      setStatusNotice(
        `Tái lập snapshot thành công cho "${reproduced.plan.plan_name}" — Tổng ngân sách: ${fmtMetricVal(reproduced.plan.total_budget.value, reproduced.plan.currency)}.`,
      );
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể tái lập từ snapshot.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleExport = async (draftId: string, format: "json" | "csv") => {
    try {
      const res = await customerApi.exportCampaignDraft(draftId, format);
      const blob = new Blob([res.content], { type: res.content_type });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = res.filename;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : "Không thể xuất kế hoạch.");
    }
  };

  const { base, conservative, optimistic, validationErrors, missingFields, status } = instantOutput;
  const activeSnapshots: BenchmarkSnapshotParameter[] =
    activePlan?.benchmark_snapshot ??
    activePlan?.budget_plan.benchmark_snapshot ??
    Object.values(suggestedMap);

  return (
    <div className="space-y-5 rounded-2xl bg-[#F5F7FA] p-3 sm:p-5">
      {/* Meta Business Suite Top Header */}
      <div className="rounded-xl border border-[#e3e8ef] bg-white p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-semibold text-[#0866FF]">
              <Layers className="h-3.5 w-3.5" /> Meta Business Suite Style • Budget Planner V2
            </div>
            <h1 className="text-lg font-bold text-[#111827]">
              Lập kế hoạch Ngân sách & Dự báo Hiệu suất Chiến dịch
            </h1>
            <p className="text-xs text-[#475467]">
              Tính toán xác định bằng công thức toán học (Python Decimal), cập nhật tức thời không gọi AI/Gateway mỗi lần chỉnh input.{" "}
              <strong className="text-[#111827]">CVR = Conversations / Reach</strong> (tính trên người tiếp cận, không tính trên Clicks).
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleFetchBenchmarkSuggestions()}
              disabled={busyAction !== null}
              className="inline-flex items-center gap-1.5 rounded-lg border border-[#0866FF] bg-white px-3 py-2 text-xs font-semibold text-[#0866FF] hover:bg-blue-50 disabled:opacity-50"
            >
              {busyAction === "suggest" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Database className="h-3.5 w-3.5" />
              )}
              Lấy Benchmark từ Registry
            </button>
            <button
              type="button"
              onClick={() => void handleBuildAndSaveDraft()}
              disabled={busyAction !== null || validationErrors.length > 0}
              className="inline-flex items-center gap-1.5 rounded-lg bg-[#0866FF] px-4 py-2 text-xs font-semibold text-white hover:bg-[#0758d6] disabled:opacity-50"
            >
              {busyAction === "save" ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Save className="h-3.5 w-3.5" />
              )}
              Lưu Kế hoạch & Snapshot
            </button>
          </div>
        </div>

        {/* Mode Toggle Tabs */}
        <div className="mt-4 flex flex-wrap gap-2 border-t border-[#e3e8ef] pt-4">
          <button
            type="button"
            onClick={() => setMode("results_to_budget")}
            className={`rounded-lg px-4 py-2 text-xs font-semibold transition ${
              mode === "results_to_budget"
                ? "bg-[#0866FF] text-white shadow-sm"
                : "border border-[#d0d7e2] bg-white text-[#475467] hover:bg-[#F5F7FA]"
            }`}
          >
            1. Goal-Based Planning (Từ Mục tiêu → Ngân sách)
          </button>
          <button
            type="button"
            onClick={() => setMode("budget_to_results")}
            className={`rounded-lg px-4 py-2 text-xs font-semibold transition ${
              mode === "budget_to_results"
                ? "bg-[#0866FF] text-white shadow-sm"
                : "border border-[#d0d7e2] bg-white text-[#475467] hover:bg-[#F5F7FA]"
            }`}
          >
            2. Budget-Based Planning (Từ Ngân sách → Hiệu suất)
          </button>
        </div>
      </div>

      {/* Reference Ad Handoff Notice (from ADS Detail) */}
      {sourceAd && (
        <div className="rounded-xl border border-blue-200 bg-white p-4 space-y-2">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2 text-xs font-semibold text-[#0866FF]">
              <Sparkles className="h-4 w-4" /> Tham chiếu từ ADS Detail: {sourceAd.page_name ?? sourceAd.library_id} ({sourceAd.library_id})
            </div>
            <span className="rounded-full bg-[#eef2f7] px-2.5 py-0.5 text-[10px] font-medium text-[#475467]">
              Chỉ chuyển dữ liệu công khai • Không sao chép cấu hình riêng tư của đối thủ
            </span>
          </div>
          <div className="grid gap-2 text-[11px] text-[#475467] sm:grid-cols-4">
            <div>Quốc gia: <strong className="text-[#111827]">{sourceAd.country_code ?? "Chưa rõ"}</strong></div>
            <div>Ngành hàng: <strong className="text-[#111827]">{sourceAd.category ?? "Chưa phân loại"}</strong></div>
            <div>Nền tảng: <strong className="text-[#111827]">{sourceAd.publisher_platforms.join(", ") || sourceAd.platform}</strong></div>
            <div>Creative: <strong className="text-[#111827]">{creativeFormat}</strong></div>
          </div>
        </div>
      )}

      {statusNotice && (
        <div className="flex items-start gap-2 rounded-xl border border-green-200 bg-green-50 p-3 text-xs text-green-800">
          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-green-600" />
          <span>{statusNotice}</span>
        </div>
      )}

      {errorMsg && (
        <div className="flex items-start gap-2 rounded-xl border border-red-200 bg-red-50 p-3 text-xs text-red-700">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
          <span>{errorMsg}</span>
        </div>
      )}

      {/* Main Split Workspace: Left = Input Panel, Right = Results + Analysis */}
      <div className="grid gap-5 lg:grid-cols-12">
        {/* LEFT COLUMN: KHU VỰC NHẬP THÔNG TIN */}
        <section className="space-y-4 lg:col-span-5">
          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-4">
            <h2 className="text-sm font-bold text-[#111827]">Khu vực nhập thông tin</h2>

            <div className="space-y-3 text-xs">
              <label className="block space-y-1">
                <span className="font-medium text-[#475467]">Tên kế hoạch</span>
                <input
                  type="text"
                  value={planName}
                  onChange={(e) => setPlanName(e.target.value)}
                  className="w-full rounded-lg border border-[#d0d7e2] px-3 py-2 text-xs text-[#111827]"
                />
              </label>

              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Quốc gia (Country)</span>
                  <select
                    value={country}
                    onChange={(e) => setCountry(e.target.value)}
                    className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="VN">VN — Việt Nam</option>
                    <option value="US">US — United States</option>
                    <option value="SG">SG — Singapore</option>
                    <option value="TH">TH — Thailand</option>
                    <option value="ID">ID — Indonesia</option>
                    <option value="GB">GB — United Kingdom</option>
                    <option value="EU">EU — European Union</option>
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Ngành hàng (Industry)</span>
                  <input
                    type="text"
                    value={industry}
                    onChange={(e) => setIndustry(e.target.value)}
                    placeholder="VD: ecommerce, fashion, beauty..."
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-2 text-xs"
                  />
                </label>
              </div>

              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Nền tảng phân phối</span>
                  <select
                    value={publisherPlatform}
                    onChange={(e) => setPublisherPlatform(e.target.value)}
                    className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="facebook">Facebook</option>
                    <option value="instagram">Instagram</option>
                    <option value="messenger">Messenger</option>
                    <option value="audience_network">Audience Network</option>
                    <option value="threads">Threads</option>
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Mục tiêu chiến dịch</span>
                  <select
                    value={objective}
                    onChange={(e) => {
                      const nextObj = e.target.value as "reach" | "traffic" | "messages";
                      setObjective(nextObj);
                      if (nextObj === "reach") setTargetMetric("reach");
                      if (nextObj === "traffic") setTargetMetric("clicks");
                      if (nextObj === "messages") setTargetMetric("conversations");
                    }}
                    className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="messages">Messages (Hội thoại)</option>
                    <option value="traffic">Traffic (Lưu lượng / Click)</option>
                    <option value="reach">Reach / Awareness (Tiếp cận)</option>
                  </select>
                </label>
              </div>

              <div className="grid gap-2.5 sm:grid-cols-3">
                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Tiền tệ</span>
                  <select
                    value={currency}
                    onChange={(e) => setCurrency(e.target.value)}
                    className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="VND">VND (0 số lẻ)</option>
                    <option value="USD">USD (2 số lẻ)</option>
                    <option value="EUR">EUR (2 số lẻ)</option>
                    <option value="SGD">SGD (2 số lẻ)</option>
                  </select>
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Thời gian chạy (ngày)</span>
                  <input
                    type="number"
                    min={1}
                    max={3650}
                    value={days}
                    onChange={(e) => setDays(e.target.value)}
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-2 text-xs"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Loại Creative</span>
                  <select
                    value={creativeFormat}
                    onChange={(e) =>
                      setCreativeFormat(e.target.value as "image" | "video" | "carousel" | "mixed")
                    }
                    className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                  >
                    <option value="image">Image</option>
                    <option value="video">Video</option>
                    <option value="carousel">Carousel</option>
                    <option value="mixed">Mixed</option>
                  </select>
                </label>
              </div>

              {/* Dynamic Mode Inputs */}
              {mode === "results_to_budget" ? (
                <div className="grid gap-2.5 rounded-lg border border-blue-100 bg-blue-50/50 p-3 sm:grid-cols-2">
                  <label className="block space-y-1">
                    <span className="font-semibold text-[#0866FF]">Chỉ số mục tiêu</span>
                    <select
                      value={targetMetric}
                      onChange={(e) => setTargetMetric(e.target.value as PlannerGoalMetric)}
                      className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                    >
                      <option value="conversations">Conversations (Hội thoại)</option>
                      <option value="clicks">Clicks (Lượt nhấp)</option>
                      <option value="reach">Reach (Lượt tiếp cận)</option>
                      <option value="impressions">Impressions (Lượt hiển thị)</option>
                    </select>
                  </label>
                  <label className="block space-y-1">
                    <span className="font-semibold text-[#0866FF]">Kết quả mong muốn</span>
                    <input
                      type="number"
                      min={1}
                      value={targetResults}
                      onChange={(e) => setTargetResults(e.target.value)}
                      className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs font-semibold"
                    />
                  </label>
                </div>
              ) : (
                <div className="space-y-2 rounded-lg border border-blue-100 bg-blue-50/50 p-3">
                  <div className="flex items-center gap-2 text-[11px] font-semibold text-[#0866FF]">
                    <button
                      type="button"
                      onClick={() => setBudgetInputType("total")}
                      className={`rounded-md px-2.5 py-1 ${
                        budgetInputType === "total"
                          ? "bg-[#0866FF] text-white"
                          : "bg-white text-[#475467] border border-[#d0d7e2]"
                      }`}
                    >
                      Tổng ngân sách
                    </button>
                    <button
                      type="button"
                      onClick={() => setBudgetInputType("daily")}
                      className={`rounded-md px-2.5 py-1 ${
                        budgetInputType === "daily"
                          ? "bg-[#0866FF] text-white"
                          : "bg-white text-[#475467] border border-[#d0d7e2]"
                      }`}
                    >
                      Ngân sách mỗi ngày
                    </button>
                  </div>
                  <div className="grid gap-2.5 sm:grid-cols-2">
                    <label className="block space-y-1">
                      <span className="font-medium text-[#111827]">
                        {budgetInputType === "total"
                          ? `Tổng ngân sách (${currency})`
                          : `Ngân sách mỗi ngày (${currency})`}
                      </span>
                      <input
                        type="text"
                        value={budgetInputType === "total" ? totalBudget : dailyBudget}
                        onChange={(e) =>
                          budgetInputType === "total"
                            ? setTotalBudget(e.target.value)
                            : setDailyBudget(e.target.value)
                        }
                        className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs font-semibold"
                      />
                    </label>
                    <label className="block space-y-1">
                      <span className="font-medium text-[#475467]">Chỉ số trọng tâm dự báo</span>
                      <select
                        value={targetMetric}
                        onChange={(e) => setTargetMetric(e.target.value as PlannerGoalMetric)}
                        className="w-full rounded-lg border border-[#d0d7e2] bg-white px-2.5 py-2 text-xs"
                      >
                        <option value="conversations">Conversations</option>
                        <option value="clicks">Clicks</option>
                        <option value="reach">Reach</option>
                        <option value="impressions">Impressions</option>
                      </select>
                    </label>
                  </div>
                </div>
              )}

              {/* Core Metric Parameters */}
              <div className="flex items-center justify-between pt-1">
                <span className="font-semibold text-[#111827]">Tham số tính toán (CPM, Freq, CTR, CVR)</span>
                <button
                  type="button"
                  onClick={() => setShowScenarioBounds((v) => !v)}
                  className="text-[11px] font-semibold text-[#0866FF] hover:underline"
                >
                  {showScenarioBounds ? "Ẩn khoảng 3 kịch bản" : "Nhập riêng Conservative / Optimistic"}
                </button>
              </div>

              <div className="grid gap-2.5 sm:grid-cols-2">
                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">CPM ({currency} / 1.000 lượt hiển thị)</span>
                  <input
                    type="text"
                    value={cpmBase}
                    onChange={(e) => setCpmBase(e.target.value)}
                    placeholder="VD: 40000"
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="font-medium text-[#475467]">Frequency (I / R, ≥ 1)</span>
                  <input
                    type="text"
                    value={freqBase}
                    onChange={(e) => setFreqBase(e.target.value)}
                    placeholder="VD: 1.5"
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
                  />
                </label>
                <label className="block space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-[#475467]">CTR (Thập phân 0..1)</span>
                    <span className="text-[10px] text-[#0866FF]">{fmtPercentHint(ctrBase)}</span>
                  </div>
                  <input
                    type="text"
                    value={ctrBase}
                    onChange={(e) => setCtrBase(e.target.value)}
                    placeholder="VD: 0.015 (= 1.5%)"
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
                  />
                </label>
                <label className="block space-y-1">
                  <div className="flex items-center justify-between">
                    <span className="font-medium text-[#475467]">CVR trên Reach (0..1)</span>
                    <span className="text-[10px] text-[#0866FF]">{fmtPercentHint(cvrBase)}</span>
                  </div>
                  <input
                    type="text"
                    value={cvrBase}
                    onChange={(e) => setCvrBase(e.target.value)}
                    placeholder="VD: 0.008 (= 0.8%)"
                    className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
                  />
                </label>
              </div>
              <div className="rounded-md bg-[#F5F7FA] px-2.5 py-1.5 text-[11px] text-[#475467]">
                Định nghĩa chuẩn: <strong className="text-[#111827]">CVR = Conversations / Reach</strong> (tính trên người tiếp cận duy nhất, không tính trên Clicks). Để trống chỉ số nào sẽ trả về <code className="font-mono">Chưa có dữ liệu</code> thay vì 0.
              </div>

              {showScenarioBounds && (
                <div className="space-y-2 rounded-lg border border-[#e3e8ef] bg-[#F5F7FA] p-3 text-[11px]">
                  <div className="font-semibold text-[#111827]">
                    Khoảng kịch bản tùy chỉnh (không tự suy ±20%/±30%)
                  </div>
                  {[
                    { label: "CPM", cons: cpmCons, setCons: setCpmCons, opt: cpmOpt, setOpt: setCpmOpt, hint: "Cons cao / Opt thấp" },
                    { label: "Freq", cons: freqCons, setCons: setFreqCons, opt: freqOpt, setOpt: setFreqOpt, hint: "Cons cao / Opt thấp" },
                    { label: "CTR", cons: ctrCons, setCons: setCtrCons, opt: ctrOpt, setOpt: setCtrOpt, hint: "Cons thấp / Opt cao" },
                    { label: "CVR", cons: cvrCons, setCons: setCvrCons, opt: cvrOpt, setOpt: setCvrOpt, hint: "Cons thấp / Opt cao" },
                  ].map((item) => (
                    <div key={item.label} className="grid grid-cols-3 items-center gap-2">
                      <span className="font-medium text-[#475467]">
                        {item.label} <span className="text-[10px] text-[#667085]">({item.hint})</span>
                      </span>
                      <input
                        type="text"
                        value={item.cons}
                        onChange={(e) => item.setCons(e.target.value)}
                        placeholder="Conservative"
                        className="rounded border border-[#d0d7e2] bg-white px-2 py-1 text-xs"
                      />
                      <input
                        type="text"
                        value={item.opt}
                        onChange={(e) => item.setOpt(e.target.value)}
                        placeholder="Optimistic"
                        className="rounded border border-[#d0d7e2] bg-white px-2 py-1 text-xs"
                      />
                    </div>
                  ))}
                </div>
              )}

              {validationErrors.length > 0 && (
                <div className="rounded-lg border border-red-200 bg-red-50 p-2.5 text-[11px] text-red-700 space-y-1">
                  {validationErrors.map((err) => (
                    <div key={err}>• {err}</div>
                  ))}
                </div>
              )}
            </div>
          </div>

          {/* Editable Product & Copy Info */}
          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-2.5 text-xs">
            <div className="font-semibold text-[#111827]">Thông tin sản phẩm & nội dung quảng cáo (tùy chọn lưu nháp)</div>
            <input
              type="text"
              value={productName}
              onChange={(e) => setProductName(e.target.value)}
              placeholder="Tên sản phẩm / dịch vụ"
              className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
            />
            <input
              type="text"
              value={editableHeadline}
              onChange={(e) => setEditableHeadline(e.target.value)}
              placeholder="Tiêu đề quảng cáo gợi ý"
              className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
            />
            <div className="grid gap-2 sm:grid-cols-2">
              <input
                type="text"
                value={editableCta}
                onChange={(e) => setEditableCta(e.target.value)}
                placeholder="CTA (VD: Nhắn tin ngay)"
                className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
              />
              <input
                type="url"
                value={landingUrl}
                onChange={(e) => setLandingUrl(e.target.value)}
                placeholder="Landing URL (https://...)"
                className="w-full rounded-lg border border-[#d0d7e2] px-2.5 py-1.5 text-xs"
              />
            </div>
          </div>
        </section>

        {/* RIGHT COLUMN: KHU VỰC KẾT QUẢ & PHÂN TÍCH */}
        <section className="space-y-4 lg:col-span-7">
          {/* Missing-data / Status Banner */}
          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-bold text-[#111827]">Khu vực kết quả (Kịch bản Base)</h2>
              <div className="flex items-center gap-2">
                <span
                  className={`rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${
                    status === "AVAILABLE"
                      ? "border-green-200 bg-green-50 text-green-700"
                      : status === "PARTIAL"
                        ? "border-blue-200 bg-blue-50 text-[#0866FF]"
                        : "border-amber-200 bg-amber-50 text-amber-800"
                  }`}
                >
                  {status === "AVAILABLE"
                    ? "ĐỦ DỮ LIỆU"
                    : status === "PARTIAL"
                      ? "ĐỦ CHỈ SỐ CHÍNH (PARTIAL)"
                      : "INSUFFICIENT_DATA"}
                </span>
              </div>
            </div>

            {missingFields.length > 0 && (
              <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-600" />
                <span>Thiếu benchmark/tham số:</span>
                {missingFields.map((field) => (
                  <code
                    key={field}
                    className="rounded border border-amber-300 bg-white px-1.5 py-0.5 font-mono text-[10px] font-semibold"
                  >
                    {field}
                  </code>
                ))}
              </div>
            )}

            {/* 9 Required Result KPI Cards */}
            <div className="grid gap-3 sm:grid-cols-3">
              {[
                { label: "Tổng ngân sách", value: fmtMetricVal(base.totalBudget, currency), accent: "border-l-4 border-l-[#0866FF]" },
                { label: "Ngân sách mỗi ngày", value: fmtMetricVal(base.dailyBudget, currency), accent: "border-l-4 border-l-[#0866FF]" },
                { label: "Impressions", value: fmtMetricVal(base.impressions), accent: "border-l-4 border-l-indigo-500" },
                { label: "Reach (Người tiếp cận)", value: fmtMetricVal(base.reach), accent: "border-l-4 border-l-purple-500" },
                { label: "Clicks", value: fmtMetricVal(base.clicks), accent: "border-l-4 border-l-emerald-500" },
                { label: "Conversations (Hội thoại)", value: fmtMetricVal(base.conversations), accent: "border-l-4 border-l-orange-500" },
                { label: "CPC (Chi phí / Click)", value: fmtMetricVal(base.cpc, currency), accent: "" },
                { label: "Chi phí mỗi hội thoại", value: fmtMetricVal(base.costPerConversation, currency), accent: "" },
                { label: "Chi phí mỗi 1.000 Reach", value: fmtMetricVal(base.costPer1000Reach, currency), accent: "" },
              ].map((card) => (
                <div
                  key={card.label}
                  className={`rounded-lg border border-[#e3e8ef] bg-[#F5F7FA] p-3 ${card.accent}`}
                >
                  <div className="text-[11px] text-[#667085]">{card.label}</div>
                  <div className="mt-1 text-sm font-bold tabular-nums text-[#111827]">
                    {card.value}
                  </div>
                </div>
              ))}
            </div>
          </div>

          {/* KHU VỰC PHÂN TÍCH: 3-Scenario Table + Charts */}
          <PlannerCharts
            mode={mode}
            targetMetric={targetMetric}
            currency={currency}
            conservative={conservative}
            base={base}
            optimistic={optimistic}
          />

          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-bold text-[#111827]">
                <BarChart3 className="h-4 w-4 text-[#0866FF]" /> So sánh 3 kịch bản: Conservative • Base • Optimistic
              </h3>
              <span className="text-[11px] text-[#667085]">
                {mode === "results_to_budget"
                  ? "Goal-Based: hiển thị khoảng ngân sách cần thiết"
                  : "Budget-Based: hiển thị khoảng hiệu suất dự kiến"}
              </span>
            </div>

            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-[#e3e8ef] text-[11px] text-[#667085]">
                    <th className="py-2 pr-3 font-medium">Chỉ số</th>
                    <th className="py-2 px-2 font-semibold text-orange-700">Conservative</th>
                    <th className="py-2 px-2 font-semibold text-[#0866FF]">Base</th>
                    <th className="py-2 pl-2 font-semibold text-green-700">Optimistic</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#eef2f7] tabular-nums">
                  {[
                    { name: "Tổng ngân sách", f: "totalBudget" as const, curr: currency },
                    { name: "Ngân sách / ngày", f: "dailyBudget" as const, curr: currency },
                    { name: "Impressions", f: "impressions" as const },
                    { name: "Reach", f: "reach" as const },
                    { name: "Clicks", f: "clicks" as const },
                    { name: "Conversations", f: "conversations" as const },
                    { name: "CPC", f: "cpc" as const, curr: currency },
                    { name: "Chi phí / Hội thoại", f: "costPerConversation" as const, curr: currency },
                    { name: "Chi phí / 1.000 Reach", f: "costPer1000Reach" as const, curr: currency },
                  ].map((row) => (
                    <tr key={row.name}>
                      <td className="py-2 pr-3 font-medium text-[#475467]">{row.name}</td>
                      <td className="py-2 px-2 text-[#111827]">{fmtMetricVal(conservative[row.f], row.curr)}</td>
                      <td className="py-2 px-2 font-bold text-[#0866FF]">{fmtMetricVal(base[row.f], row.curr)}</td>
                      <td className="py-2 pl-2 text-[#111827]">{fmtMetricVal(optimistic[row.f], row.curr)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="flex items-start gap-2 rounded-lg bg-[#F5F7FA] p-2.5 text-[11px] text-[#475467]">
              <Info className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[#0866FF]" />
              <span>
                Conservative = CPM cao, Frequency cao, CTR thấp, CVR thấp. Optimistic = CPM thấp, Frequency thấp, CTR cao, CVR cao. ToolNet không cam kết kết quả phân phối quảng cáo thực tế.
              </span>
            </div>
          </div>

          {/* Owned Campaign Weighted Calibration */}
          <CalibrationPanel
            currency={currency}
            country={country}
            industry={industry}
            publisherPlatform={publisherPlatform}
            objective={objective}
            onApplyCalibrated={applyCalibratedMetrics}
          />

          {/* Benchmark Intelligence & Assumptions */}
          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h3 className="flex items-center gap-1.5 text-xs font-bold text-[#111827]">
                <ShieldCheck className="h-4 w-4 text-[#0866FF]" /> Benchmark Intelligence & Giả định
              </h3>
              {activePlan?.budget_plan && (
                <span className="text-[11px] font-medium text-[#475467]">
                  Mức độ tin cậy: <strong>{CONFIDENCE_LABELS[activePlan.budget_plan.confidence_level]}</strong> • Formula: <code className="font-mono">{activePlan.formula_version ?? "v2"}</code>
                </span>
              )}
            </div>

            {activeSnapshots.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-[11px]">
                  <thead>
                    <tr className="border-b border-[#e3e8ef] text-[#667085]">
                      <th className="py-1.5 pr-2">Tham số</th>
                      <th className="py-1.5 px-2">Phân loại</th>
                      <th className="py-1.5 px-2">Base</th>
                      <th className="py-1.5 px-2">Tin cậy</th>
                      <th className="py-1.5 px-2">Cỡ mẫu / Nguồn</th>
                      <th className="py-1.5 pl-2">Phiên bản</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#eef2f7]">
                    {activeSnapshots.map((s) => {
                      const badge = CLASSIFICATION_STYLES[s.classification];
                      return (
                        <tr key={s.parameter_name}>
                          <td className="py-1.5 pr-2 font-mono font-semibold text-[#111827]">{s.parameter_name}</td>
                          <td className="py-1.5 px-2">
                            <span className={`inline-block rounded-full border px-2 py-0.5 text-[10px] font-semibold ${badge.cls}`}>
                              {badge.label}
                            </span>
                          </td>
                          <td className="py-1.5 px-2 tabular-nums">
                            {s.base_value !== null ? `${s.base_value} ${s.currency ?? ""}` : "UNAVAILABLE"}
                          </td>
                          <td className="py-1.5 px-2">{CONFIDENCE_LABELS[s.confidence_level]}</td>
                          <td className="py-1.5 px-2 text-[#475467]">
                            {s.sample_size ? `n=${s.sample_size.toLocaleString("vi-VN")} • ` : ""}
                            {s.data_source || s.note || "—"}
                          </td>
                          <td className="py-1.5 pl-2 font-mono text-[#667085]">{s.version || "—"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-[11px] text-[#667085]">
                Hiện đang tính trực tiếp từ giả định người dùng nhập (USER_PROVIDED). Nhấn <strong>Lấy Benchmark từ Registry</strong> để tra cứu dữ liệu Admin đã xác minh.
              </p>
            )}
          </div>

          {/* Saved Drafts & Reproducibility */}
          <div className="rounded-xl border border-[#e3e8ef] bg-white p-4 space-y-3">
            <h3 className="text-xs font-bold text-[#111827]">Kế hoạch đã lưu (Neon Campaign Drafts)</h3>
            {!authenticated ? (
              <p className="text-xs text-[#667085]">Đăng nhập để lưu, mở lại, tái lập từ snapshot và xuất JSON/CSV.</p>
            ) : loadingDrafts ? (
              <div className="flex items-center gap-2 text-xs text-[#667085]">
                <Loader2 className="h-3.5 w-3.5 animate-spin" /> Đang tải nháp đã lưu...
              </div>
            ) : drafts.length === 0 ? (
              <p className="text-xs text-[#667085]">Chưa có nháp chiến dịch nào được lưu.</p>
            ) : (
              <div className="space-y-2">
                {drafts.map((d) => (
                  <div
                    key={d.draft_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[#e3e8ef] bg-[#F5F7FA] p-3 text-xs"
                  >
                    <div>
                      <div className="font-semibold text-[#111827]">
                        {d.plan.plan_name}{" "}
                        <span className="font-mono text-[10px] text-[#667085]">
                          (v{d.version} • {d.plan.formula_version ?? "v1"} • {d.plan.objective})
                        </span>
                      </div>
                      <div className="text-[11px] text-[#475467]">
                        Ngân sách: {fmtMetricVal(d.plan.total_budget.value, d.plan.currency)} •{" "}
                        {d.plan.campaign_duration_days} ngày • {d.plan.geographic_scope}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => loadDraftIntoWorkspace(d)}
                        className="rounded-md border border-[#d0d7e2] bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-zinc-50"
                      >
                        Nạp vào Planner
                      </button>
                      <button
                        type="button"
                        disabled={busyAction === `reproduce:${d.draft_id}`}
                        onClick={() => void handleReproduceDraft(d.draft_id)}
                        className="inline-flex items-center gap-1 rounded-md border border-blue-200 bg-blue-50 px-2.5 py-1 text-[11px] font-medium text-[#0866FF]"
                      >
                        <RefreshCw className="h-3 w-3" /> Tái lập Snapshot
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void customerApi
                            .duplicateCampaignDraft(d.draft_id, `${d.plan.plan_name} (Bản sao)`)
                            .then((copy) => setDrafts((prev) => [copy, ...prev]))
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-[#d0d7e2] bg-white px-2 py-1 text-[11px]"
                        title="Nhân bản"
                      >
                        <Copy className="h-3 w-3" />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleExport(d.draft_id, "csv")}
                        className="inline-flex items-center gap-1 rounded-md border border-[#d0d7e2] bg-white px-2 py-1 text-[11px]"
                        title="Xuất CSV"
                      >
                        <Download className="h-3 w-3" /> CSV
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleExport(d.draft_id, "json")}
                        className="inline-flex items-center gap-1 rounded-md border border-[#d0d7e2] bg-white px-2 py-1 text-[11px]"
                        title="Xuất JSON"
                      >
                        <Download className="h-3 w-3" /> JSON
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void customerApi.deleteCampaignDraft(d.draft_id).then(() => {
                            setDrafts((prev) => prev.filter((item) => item.draft_id !== d.draft_id));
                          })
                        }
                        className="inline-flex items-center gap-1 rounded-md border border-red-200 bg-red-50 px-2 py-1 text-[11px] text-red-600"
                        title="Xóa nháp"
                      >
                        <Trash2 className="h-3 w-3" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </div>
    </div>
  );
}

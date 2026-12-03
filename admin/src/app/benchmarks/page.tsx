"use client";

import React, { useEffect, useMemo, useState } from "react";
import { AdminShell } from "@/components/AdminShell";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type {
  AdminAuditLogEntry,
  BenchmarkConfidenceLevel,
  BenchmarkDataSourceType,
  BenchmarkSummary,
} from "@/types/admin";

function isRateKind(kind: BenchmarkSummary["kind"]): boolean {
  return kind === "ctr" || kind === "conversation_rate";
}

function isLowConservativeKind(kind: BenchmarkSummary["kind"]): boolean {
  return isRateKind(kind) || kind === "daily_budget";
}

function isCurrencyKind(kind: BenchmarkSummary["kind"]): boolean {
  return (
    kind === "daily_budget" ||
    kind === "cpm" ||
    kind === "cpc" ||
    kind === "cost_per_conversation"
  );
}

export default function AdminBenchmarksPage() {
  const { admin } = useAdminAuth();
  const [items, setItems] = useState<BenchmarkSummary[]>([]);
  const [auditLogs, setAuditLogs] = useState<AdminAuditLogEntry[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Filters
  const [filterScope, setFilterScope] = useState("");
  const [filterIndustry, setFilterIndustry] = useState("");
  const [filterObjective, setFilterObjective] = useState("");
  const [filterKind, setFilterKind] = useState("");
  const [includeRevoked, setIncludeRevoked] = useState(true);

  // Create / Edit Form state
  const [editingId, setEditingId] = useState<string | null>(null);
  const [kind, setKind] = useState<BenchmarkSummary["kind"]>("cpm");
  const [geographicScope, setGeographicScope] = useState("country:VN");
  const [platform, setPlatform] = useState("meta");
  const [rateUnit, setRateUnit] = useState<"percent" | "fraction">("fraction");
  const [budgetBasis, setBudgetBasis] = useState<NonNullable<BenchmarkSummary["budget_basis"]> | "">("");
  const [basis,setBasis]=useState<"clicks"|"reach"|"">("");
  const [publisherPlatform, setPublisherPlatform] = useState("facebook");
  const [mediaType, setMediaType] = useState<"" | "image" | "video" | "mixed">("");
  const [industry, setIndustry] = useState("");
  const [adObjective, setAdObjective] = useState("messages");
  const [currency, setCurrency] = useState("VND");
  const [conservativeVal, setConservativeVal] = useState("");
  const [baseVal, setBaseVal] = useState("");
  const [optimisticVal, setOptimisticVal] = useState("");
  const [sampleSize, setSampleSize] = useState("");
  const [dataSourceType, setDataSourceType] =
    useState<BenchmarkDataSourceType>("ADMIN_CONFIGURED");
  const [confidenceLevel, setConfidenceLevel] =
    useState<BenchmarkConfidenceLevel>("medium");
  const [sourceRef, setSourceRef] = useState("");
  const [methodology, setMethodology] = useState(
    "",
  );
  const [obsStart, setObsStart] = useState("");
  const [obsEnd, setObsEnd] = useState("");
  const [validFromDate, setValidFromDate] = useState("");
  const [validUntilDate, setValidUntilDate] = useState("");
  const [benchmarkVersion, setBenchmarkVersion] = useState("bm-v2.0");
  const [configVersion, setConfigVersion] = useState("cfg-v2.0");
  const [formulaVersion, setFormulaVersion] = useState("campaign-planner-v2.0");
  const [verified, setVerified] = useState(false);
  const [saving, setSaving] = useState(false);
  const [referenceNowMs, setReferenceNowMs] = useState<number>(() => Date.now());

  const loadAll = async () => {
    try {
      const [bmList, logs] = await Promise.all([
        adminApi.listBenchmarks({
          include_revoked: includeRevoked,
          geographic_scope: filterScope.trim() || undefined,
          industry: filterIndustry.trim() || undefined,
          ad_objective: filterObjective.trim() || undefined,
          kind: filterKind || undefined,
        }),
        adminApi.listAuditLogs({ target_type: "benchmark", limit: 50 }),
      ]);
      setItems(bmList);
      setAuditLogs(logs);
      setReferenceNowMs(Date.now());
      setErrorMsg(null);
    } catch (err) {
      setErrorMsg(
        err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Không thể tải danh sách benchmark.",
      );
    }
  };

  useEffect(() => {
    if (admin) void loadAll();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [admin, includeRevoked]);

  const resetForm = () => {
    setEditingId(null);
    setBudgetBasis("");
    setBasis("");
    setRateUnit("fraction");
    setKind("cpm");
    setGeographicScope("country:VN");
    setPlatform("meta");
    setPublisherPlatform("facebook");
    setMediaType("");
    setIndustry("");
    setAdObjective("messages");
    setCurrency("VND");
    setConservativeVal("");
    setBaseVal("");
    setOptimisticVal("");
    setSampleSize("");
    setDataSourceType("ADMIN_CONFIGURED");
    setConfidenceLevel("medium");
    setSourceRef("");
    setMethodology("");
    setObsStart("");
    setObsEnd("");
    setValidFromDate("");
    setValidUntilDate("");
    setBenchmarkVersion("bm-v2.0");
    setConfigVersion("cfg-v2.0");
    setFormulaVersion("campaign-planner-v2.0");
    setVerified(false);
  };

  const startEdit = (b: BenchmarkSummary) => {
    setEditingId(b.benchmark_id);
    setRateUnit(b.rate_unit);
    setBudgetBasis(b.budget_basis || "");
    setBasis(b.conversion_basis||"");
    setKind(b.kind);
    setGeographicScope(b.geographic_scope);
    setPlatform(b.platform);
    setPublisherPlatform(b.publisher_platform || "");
    setMediaType((b.media_type as "" | "image" | "video" | "mixed") || "");
    setIndustry(b.industry || "");
    setAdObjective(b.ad_objective || "");
    setCurrency(b.currency || "VND");
    setConservativeVal(
      String(b.conservative_value ?? (isLowConservativeKind(b.kind) ? b.lower_bound : b.upper_bound)),
    );
    setBaseVal(String(b.base_value ?? b.effective_base_value ?? ""));
    setOptimisticVal(
      String(b.optimistic_value ?? (isLowConservativeKind(b.kind) ? b.upper_bound : b.lower_bound)),
    );
    setSampleSize(b.sample_size ? String(b.sample_size) : "");
    setDataSourceType(b.data_source_type || "ADMIN_CONFIGURED");
    setConfidenceLevel(b.confidence_level || "medium");
    setSourceRef(b.source_reference);
    setMethodology(b.methodology);
    setObsStart(b.observation_period_start || "");
    setObsEnd(b.observation_period_end || "");
    setValidFromDate(b.valid_from.slice(0, 10));
    setValidUntilDate(b.valid_until.slice(0, 10));
    setBenchmarkVersion(b.benchmark_version);
    setConfigVersion(b.configuration_version);
    setFormulaVersion(b.formula_version || "campaign-planner-v2.0");
    setVerified(b.verified);
    setNotice(`Đang chỉnh sửa benchmark ${b.kind} (${b.geographic_scope}).`);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setNotice(null);
    setErrorMsg(null);
    try {
      const rateMode = isRateKind(kind);
      const needsCurr = isCurrencyKind(kind);
      const validFromIso = `${validFromDate}T00:00:00Z`;
      const validUntilIso = `${validUntilDate}T23:59:59Z`;

      if (editingId) {
        const res = await adminApi.updateBenchmark(editingId, {
          geographic_scope: geographicScope.trim(),
          platform: platform.trim(),
          rate_unit: rateMode ? rateUnit : "fraction",
          budget_basis: kind === "daily_budget" ? budgetBasis || null : null,
          conversion_basis: kind==="conversation_rate"?basis||null:null,
          publisher_platform: publisherPlatform.trim() || null,
          media_type: mediaType || null,
          industry: industry.trim() || null,
          ad_objective: adObjective.trim() || null,
          currency: needsCurr ? currency.trim().toUpperCase() : null,
          conservative_value: conservativeVal.trim(),
          base_value: baseVal.trim() || null,
          optimistic_value: optimisticVal.trim(),
          valid_from: validFromIso,
          valid_until: validUntilIso,
          source_reference: sourceRef.trim(),
          methodology: methodology.trim(),
          benchmark_version: benchmarkVersion.trim(),
          configuration_version: configVersion.trim(),
          formula_version: formulaVersion.trim() || "campaign-planner-v2.0",
          data_source_type: dataSourceType,
          sample_size: sampleSize.trim() ? Number(sampleSize) : null,
          confidence_level: confidenceLevel,
          observation_period_start: obsStart || null,
          observation_period_end: obsEnd || null,
          verified,
        });
        setNotice(
          `Đã cập nhật benchmark (${res.benchmark.kind}) • Vô hiệu hóa ${res.estimates_invalidated} estimates & ${res.analytics_invalidated} analytics.`,
        );
        resetForm();
      } else {
        const res = await adminApi.createBenchmark({
          kind,
          geographic_scope: geographicScope.trim(),
          platform: platform.trim(),
          rate_unit: rateMode ? rateUnit : "fraction",
          budget_basis: kind === "daily_budget" ? budgetBasis || null : null,
          conversion_basis: kind==="conversation_rate"?basis||null:null,
          publisher_platform: publisherPlatform.trim() || null,
          media_type: mediaType || null,
          industry: industry.trim() || null,
          ad_objective: adObjective.trim() || null,
          currency: needsCurr ? currency.trim().toUpperCase() : null,
          conservative_value: conservativeVal.trim(),
          base_value: baseVal.trim() || null,
          optimistic_value: optimisticVal.trim(),
          valid_from: validFromIso,
          valid_until: validUntilIso,
          source_reference: sourceRef.trim(),
          methodology: methodology.trim(),
          benchmark_version: benchmarkVersion.trim(),
          configuration_version: configVersion.trim(),
          formula_version: formulaVersion.trim() || "campaign-planner-v2.0",
          data_source_type: dataSourceType,
          sample_size: sampleSize.trim() ? Number(sampleSize) : null,
          confidence_level: confidenceLevel,
          observation_period_start: obsStart || null,
          observation_period_end: obsEnd || null,
          verified,
        });
        setNotice(
          `Đã tạo benchmark (${res.benchmark.kind} • ${res.benchmark.geographic_scope}) • Đã vô hiệu hóa ${res.estimates_invalidated} estimates & ${res.analytics_invalidated} analytics cũ.`,
        );
        if (rateMode) resetForm();
      }
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Lỗi lưu benchmark.");
    } finally {
      setSaving(false);
    }
  };

  const handleRevoke = async (id: string, defaultReason = "Vô hiệu hóa do hết hạn hoặc không đáng tin cậy") => {
    setErrorMsg(null);
    try {
      const res = await adminApi.revokeBenchmark(id, defaultReason);
      setNotice(
        `Đã vô hiệu hóa benchmark • Vô hiệu hóa ${res.estimates_invalidated} estimates & ${res.analytics_invalidated} analytics phụ thuộc.`,
      );
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof AdminApiError ? err.message : "Không thể vô hiệu hóa benchmark.");
    }
  };

  const expiredActiveCount = useMemo(() => {
    return items.filter(
      (b) => !b.is_revoked && new Date(b.valid_until).getTime() < referenceNowMs,
    ).length;
  }, [items, referenceNowMs]);

  return (
    <AdminShell>
      <div className="space-y-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h1 className="text-lg font-semibold text-zinc-950">
              Benchmark Registry V2 — Quản trị & Phiên bản Công thức
            </h1>
            <p className="text-xs text-zinc-500">
              Thêm, chỉnh sửa, thiết lập 3 kịch bản (Conservative / Base / Optimistic), quản lý nguồn dữ liệu, thời gian quan sát và audit log. Khách hàng không thể sửa benchmark mặc định toàn hệ thống.
            </p>
          </div>
          {expiredActiveCount > 0 && (
            <span className="rounded-full border border-amber-300 bg-amber-50 px-3 py-1 text-xs font-medium text-amber-800">
              Cảnh báo: {expiredActiveCount} benchmark hết hạn vẫn đang bật
            </span>
          )}
        </div>

        {notice && (
          <div className="rounded-lg border border-blue-200 bg-blue-50 px-3 py-2 text-xs text-blue-900">
            {notice}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-xs text-red-700">
            {errorMsg}
          </div>
        )}

        {/* Create / Edit Benchmark Form */}
        <form
          onSubmit={handleSubmit}
          className="rounded-xl border border-zinc-200 bg-white p-4 space-y-3"
        >
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold text-zinc-950">
              {editingId ? `Cập nhật Benchmark (${editingId.slice(0, 8)}...)` : "Thêm Benchmark Mới"}
            </h2>
            {editingId && (
              <button
                type="button"
                onClick={resetForm}
                className="text-xs font-medium text-blue-600 hover:underline"
              >
                Hủy chỉnh sửa (chuyển sang Thêm mới)
              </button>
            )}
          </div>

          <div className="grid gap-3 text-xs sm:grid-cols-4">
            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Loại chỉ số</span>
              <select
                value={kind}
                disabled={editingId !== null}
                onChange={(e) => setKind(e.target.value as BenchmarkSummary["kind"])}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2 disabled:bg-zinc-100"
              >
                <option value="daily_budget">Ngân sách trung bình/ngày</option>
                <option value="cpm">CPM</option>
                <option value="frequency">Frequency (≥ 1)</option>
                <option value="ctr">Tỷ lệ nhấp</option>
                <option value="conversation_rate">Tỷ lệ hội thoại</option>
                <option value="cpc">CPC</option>
                <option value="cost_per_conversation">Cost Per Conversation</option>
              </select>
            </label>
            {isRateKind(kind) && <label>Đơn vị tỷ lệ
              <select value={rateUnit} onChange={event => setRateUnit(event.target.value as typeof rateUnit)}>
                <option value="fraction">Hệ số (0–1)</option><option value="percent">Phần trăm (0–100)</option>
              </select></label>}
            {kind === "daily_budget" && (
              <label>Phạm vi ngân sách ngày
                <select value={budgetBasis} onChange={event => setBudgetBasis(event.target.value as typeof budgetBasis)}>
                  <option value="">Chưa xác định</option>
                  <option value="per_ad_day">Từng quảng cáo trong ngày chạy</option>
                  <option value="shared_campaign_day">Ngân sách chung của chiến dịch (mô phỏng)</option>
                </select>
              </label>
            )}
            {kind === "conversation_rate" && <label>Mẫu số của tỷ lệ hội thoại
              <select required={verified} value={basis} onChange={event => setBasis(event.target.value as typeof basis)}>
                <option value="">Chưa xác định</option><option value="clicks">Lượt nhấp</option><option value="reach">Người tiếp cận</option>
              </select></label>}

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Quốc gia / Phạm vi</span>
              <input
                value={geographicScope}
                onChange={(e) => setGeographicScope(e.target.value)}
                placeholder="country:VN hoặc region:EU"
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Ngành hàng (Industry)</span>
              <input
                value={industry}
                onChange={(e) => setIndustry(e.target.value)}
                placeholder="VD: ecommerce (trống = chung)"
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Mục tiêu chiến dịch</span>
              <input
                value={adObjective}
                onChange={(e) => setAdObjective(e.target.value)}
                placeholder="messages / traffic / reach"
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Platform / Placement</span>
              <div className="flex gap-1.5">
                <input
                  value={platform}
                  onChange={(e) => setPlatform(e.target.value)}
                  placeholder="meta"
                  className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
                />
                <input
                  value={publisherPlatform}
                  onChange={(e) => setPublisherPlatform(e.target.value)}
                  placeholder="facebook"
                  className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
                />
              </div>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Định dạng Media</span>
              <select
                value={mediaType}
                onChange={(e) => setMediaType(e.target.value as "" | "image" | "video" | "mixed")}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              >
                <option value="">Tất cả định dạng</option>
                <option value="image">Hình ảnh (image)</option>
                <option value="video">Video (video)</option>
                <option value="mixed">Hỗn hợp (mixed)</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">
                Conservative ({isLowConservativeKind(kind) ? "Thấp" : "Cao"})
              </span>
              <input
                required value={conservativeVal}
                onChange={(e) => setConservativeVal(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Base (Trung tâm)</span>
              <input
                value={baseVal}
                onChange={(e) => setBaseVal(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2 font-semibold"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">
                Optimistic ({isLowConservativeKind(kind) ? "Cao" : "Thấp"})
              </span>
              <input
                required value={optimisticVal}
                onChange={(e) => setOptimisticVal(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            {isCurrencyKind(kind) && (
              <label className="space-y-1">
                <span className="font-medium text-zinc-600">Tiền tệ</span>
                <input
                  value={currency}
                  onChange={(e) => setCurrency(e.target.value)}
                  placeholder="VND / USD"
                  className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
                />
              </label>
            )}

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Phân loại nguồn</span>
              <select
                value={dataSourceType}
                onChange={(e) => setDataSourceType(e.target.value as BenchmarkDataSourceType)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              >
                <option value="ADMIN_CONFIGURED">ADMIN_CONFIGURED</option>
                <option value="OBSERVED">OBSERVED</option>
                <option value="ESTIMATED">ESTIMATED</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Cỡ mẫu / Độ tin cậy</span>
              <div className="flex gap-1.5">
                <input
                  type="number"
                  min={1}
                  value={sampleSize}
                  onChange={(e) => setSampleSize(e.target.value)}
                  placeholder="Sample"
                  className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
                />
                <select
                  value={confidenceLevel}
                  onChange={(e) => setConfidenceLevel(e.target.value as BenchmarkConfidenceLevel)}
                  className="w-1/2 rounded-lg border border-zinc-300 px-1.5 py-2"
                >
                  <option value="high">High</option>
                  <option value="medium">Medium</option>
                  <option value="low">Low</option>
                </select>
              </div>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Cửa sổ quan sát</span>
              <div className="flex gap-1.5">
                <input
                  type="date"
                  value={obsStart}
                  onChange={(e) => setObsStart(e.target.value)}
                  className="w-1/2 rounded-lg border border-zinc-300 px-1.5 py-2"
                />
                <input
                  type="date"
                  value={obsEnd}
                  onChange={(e) => setObsEnd(e.target.value)}
                  className="w-1/2 rounded-lg border border-zinc-300 px-1.5 py-2"
                />
              </div>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Hiệu lực (From / Until)</span>
              <div className="flex gap-1.5">
                <input
                  type="date"
                  required value={validFromDate}
                  onChange={(e) => setValidFromDate(e.target.value)}
                  className="w-1/2 rounded-lg border border-zinc-300 px-1.5 py-2"
                />
                <input
                  type="date"
                  required value={validUntilDate}
                  onChange={(e) => setValidUntilDate(e.target.value)}
                  className="w-1/2 rounded-lg border border-zinc-300 px-1.5 py-2"
                />
              </div>
            </label>

            <label className="space-y-1 sm:col-span-2">
              <span className="font-medium text-zinc-600">Nguồn dữ liệu tham chiếu (Source Ref)</span>
              <input
                required value={sourceRef}
                onChange={(e) => setSourceRef(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Benchmark / Config Version</span>
              <div className="flex gap-1.5">
                <input
                  value={benchmarkVersion}
                  onChange={(e) => setBenchmarkVersion(e.target.value)}
                  placeholder="bm-v2.0"
                  className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
                />
                <input
                  value={configVersion}
                  onChange={(e) => setConfigVersion(e.target.value)}
                  placeholder="cfg-v2.0"
                  className="w-1/2 rounded-lg border border-zinc-300 px-2 py-2"
                />
              </div>
            </label>

            <label className="space-y-1">
              <span className="font-medium text-zinc-600">Phiên bản công thức</span>
              <input
                value={formulaVersion}
                onChange={(e) => setFormulaVersion(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2 font-mono"
              />
            </label>

            <label className="space-y-1 sm:col-span-3">
              <span className="font-medium text-zinc-600">Phương pháp / Ghi chú</span>
              <input
                required value={methodology}
                onChange={(e) => setMethodology(e.target.value)}
                className="w-full rounded-lg border border-zinc-300 px-2.5 py-2"
              />
            </label>

            <div className="flex items-end justify-between gap-2">
              <label className="inline-flex items-center gap-1.5 pb-2 text-xs font-medium text-zinc-700">
                <input
                  type="checkbox"
                  checked={verified}
                  onChange={(e) => setVerified(e.target.checked)}
                />
                Verified
              </label>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-zinc-950 px-4 py-2 text-xs font-semibold text-white hover:bg-zinc-800 disabled:opacity-50"
              >
                {saving
                  ? "Đang lưu..."
                  : editingId
                    ? "Cập nhật Benchmark"
                    : "Thêm Benchmark"}
              </button>
            </div>
          </div>
        </form>

        {/* Filter Bar */}
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-zinc-200 bg-white p-3 text-xs">
          <input
            value={filterScope}
            onChange={(e) => setFilterScope(e.target.value)}
            placeholder="Lọc quốc gia (country:VN)"
            className="rounded-lg border border-zinc-300 px-2.5 py-1.5"
          />
          <input
            value={filterIndustry}
            onChange={(e) => setFilterIndustry(e.target.value)}
            placeholder="Lọc ngành hàng"
            className="rounded-lg border border-zinc-300 px-2.5 py-1.5"
          />
          <input
            value={filterObjective}
            onChange={(e) => setFilterObjective(e.target.value)}
            placeholder="Lọc mục tiêu"
            className="rounded-lg border border-zinc-300 px-2.5 py-1.5"
          />
          <select
            value={filterKind}
            onChange={(e) => setFilterKind(e.target.value)}
            className="rounded-lg border border-zinc-300 px-2.5 py-1.5"
          >
            <option value="">Tất cả chỉ số</option>
            <option value="daily_budget">Daily Budget</option>
            <option value="cpm">CPM</option>
            <option value="frequency">Frequency</option>
            <option value="ctr">CTR</option>
            <option value="conversation_rate">CVR</option>
            <option value="cpc">CPC</option>
            <option value="cost_per_conversation">Cost/Conv</option>
          </select>
          <label className="inline-flex items-center gap-1.5 px-2 text-zinc-600">
            <input
              type="checkbox"
              checked={includeRevoked}
              onChange={(e) => setIncludeRevoked(e.target.checked)}
            />
            Hiện cả đã vô hiệu hóa
          </label>
          <button
            type="button"
            onClick={() => void loadAll()}
            className="rounded-lg border border-zinc-300 bg-zinc-50 px-3 py-1.5 font-medium text-zinc-800 hover:bg-zinc-100"
          >
            Áp dụng bộ lọc
          </button>
        </div>

        {/* Benchmarks Table */}
        <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-zinc-200 bg-zinc-50 text-zinc-600">
              <tr>
                <th className="px-3 py-2.5">Chỉ số</th>
                <th className="px-3 py-2.5">Phạm vi / Ngành / Mục tiêu</th>
                <th className="px-3 py-2.5">Cons / Base / Opt</th>
                <th className="px-3 py-2.5">Nguồn & Tin cậy</th>
                <th className="px-3 py-2.5">Phiên bản & Công thức</th>
                <th className="px-3 py-2.5">Trạng thái</th>
                <th className="px-3 py-2.5 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody>
              {items.map((b) => {
                const isExpired =
                  !b.is_revoked && new Date(b.valid_until).getTime() < referenceNowMs;
                return (
                  <tr key={b.benchmark_id} className="border-b border-zinc-100 last:border-0">
                    <td className="px-3 py-2.5 font-mono font-semibold text-zinc-950">
                      {b.kind}
                      {b.currency ? ` (${b.currency})` : ""}
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="font-medium text-zinc-900">
                        {b.geographic_scope} • {b.platform}
                        {b.publisher_platform ? `/${b.publisher_platform}` : ""}
                      </div>
                      <div className="text-[11px] text-zinc-500">
                        Ngành: {b.industry || "Chung"} • Mục tiêu: {b.ad_objective || "Chung"}
                        {b.media_type ? ` • Media: ${b.media_type}` : ""}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 font-mono tabular-nums">
                      <div>
                        <span className="text-orange-700">{b.conservative_value ?? b.upper_bound}</span>
                        {" / "}
                        <strong className="text-blue-700">{b.base_value ?? b.effective_base_value ?? "—"}</strong>
                        {" / "}
                        <span className="text-green-700">{b.optimistic_value ?? b.lower_bound}</span>
                      </div>
                    </td>
                    <td className="px-3 py-2.5 text-[11px]">
                      <div className="font-semibold text-zinc-800">
                        {b.data_source_type} ({b.confidence_level || "n/a"})
                      </div>
                      <div className="text-zinc-500">
                        {b.sample_size ? `n=${b.sample_size} • ` : ""}
                        {b.observation_period_start && b.observation_period_end
                          ? `${b.observation_period_start}..${b.observation_period_end}`
                          : b.source_reference}
                      </div>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[11px]">
                      <div>{b.benchmark_version}/{b.configuration_version}</div>
                      <div className="text-zinc-500">{b.formula_version}</div>
                    </td>
                    <td className="px-3 py-2.5 text-[11px]">
                      {b.is_revoked ? (
                        <span className="rounded bg-red-50 px-2 py-0.5 font-medium text-red-700">
                          Đã vô hiệu ({b.revoked_reason})
                        </span>
                      ) : isExpired ? (
                        <span className="rounded bg-amber-100 px-2 py-0.5 font-medium text-amber-800">
                          Hết hạn ({b.valid_until.slice(0, 10)})
                        </span>
                      ) : b.verified ? (
                        <span className="rounded bg-green-50 px-2 py-0.5 font-medium text-green-700">
                          Hoạt động (Verified)
                        </span>
                      ) : (
                        <span className="rounded bg-zinc-100 px-2 py-0.5 text-zinc-600">
                          Chưa Verified
                        </span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right space-x-2">
                      {!b.is_revoked && (
                        <>
                          <button
                            type="button"
                            onClick={() => startEdit(b)}
                            className="text-xs font-medium text-blue-600 hover:underline"
                          >
                            Sửa
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              void handleRevoke(
                                b.benchmark_id,
                                isExpired
                                  ? "Vô hiệu hóa benchmark đã hết hạn"
                                  : "Vô hiệu hóa benchmark không còn tin cậy",
                              )
                            }
                            className="text-xs font-medium text-red-600 hover:underline"
                          >
                            {isExpired ? "Tắt hết hạn" : "Vô hiệu hóa"}
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        {/* Benchmark Change History (Audit Logs) */}
        <div className="rounded-xl border border-zinc-200 bg-white p-4 space-y-2">
          <h2 className="text-xs font-semibold text-zinc-950">
            Lịch sử thay đổi Benchmark (Audit Trail)
          </h2>
          {auditLogs.length === 0 ? (
            <p className="text-xs text-zinc-500">Chưa có thao tác benchmark nào được ghi nhận.</p>
          ) : (
            <div className="space-y-1.5 text-[11px]">
              {auditLogs.map((log) => (
                <div
                  key={log.audit_id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-100 bg-zinc-50 px-3 py-2"
                >
                  <div>
                    <span className="font-mono font-semibold text-zinc-900">{log.action}</span>
                    {" • "}
                    <span className="text-zinc-600">{log.actor_email}</span>
                    {" • "}
                    <span className="font-mono text-zinc-500">{log.target_id.slice(0, 8)}</span>
                  </div>
                  <div className="tabular-nums text-zinc-500">
                    {new Date(log.created_at).toLocaleString("vi-VN")}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    </AdminShell>
  );
}

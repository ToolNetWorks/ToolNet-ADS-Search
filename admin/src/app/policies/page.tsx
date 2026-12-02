"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Loader2, Play, Save, ShieldAlert, Sliders } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { AdminPolicyConfigSummary, RetentionReport } from "@/types/admin";

export default function AdminPoliciesPage() {
  const { admin, loading: authLoading } = useAdminAuth();
  const [policy, setPolicy] = useState<AdminPolicyConfigSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [runningRetention, setRunningRetention] = useState(false);
  const [retentionReport, setRetentionReport] = useState<RetentionReport | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [freshness, setFreshness] = useState("86400");
  const [batchSize, setBatchSize] = useState("100");
  const [maxPages, setMaxPages] = useState("1");
  const [maxConcurrent, setMaxConcurrent] = useState("2");
  const [retentionDays, setRetentionDays] = useState("90");
  const [retentionBatch, setRetentionBatch] = useState("200");
  const [allowLivePaid, setAllowLivePaid] = useState(false);
  const [discoveryPageSize, setDiscoveryPageSize] = useState("20");
  const [prioritizeActive, setPrioritizeActive] = useState(true);
  const [prioritizeMedia, setPrioritizeMedia] = useState(true);
  const [prioritizeRecent, setPrioritizeRecent] = useState(true);
  const [prioritizeScored, setPrioritizeScored] = useState(true);
  const [diversityEnabled, setDiversityEnabled] = useState(true);
  const [notes, setNotes] = useState("");

  useEffect(() => {
    if (!admin) return;
    setBusy(true);
    adminApi
      .getPolicies()
      .then((res) => {
        setPolicy(res);
        setFreshness(String(res.freshness_threshold_seconds));
        setBatchSize(String(res.collector_batch_size));
        setMaxPages(String(res.collector_max_pages_per_job));
        setMaxConcurrent(String(res.collector_max_concurrent_jobs));
        setRetentionDays(String(res.history_retention_days));
        setRetentionBatch(String(res.retention_batch_size));
        setAllowLivePaid(res.allow_live_refresh_for_paid_tiers);
        setDiscoveryPageSize(String(res.discovery_feed_page_size ?? 20));
        setPrioritizeActive(res.discovery_prioritize_active ?? true);
        setPrioritizeMedia(res.discovery_prioritize_media ?? true);
        setPrioritizeRecent(res.discovery_prioritize_recent ?? true);
        setPrioritizeScored(res.discovery_prioritize_scored ?? true);
        setDiversityEnabled(res.discovery_diversity_enabled ?? true);
        setNotes(res.notes ?? "");
      })
      .catch((err) => {
        setMessage(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Không tải được cấu hình policy.");
      })
      .finally(() => setBusy(false));
  }, [admin]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    setMessage(null);
    try {
      const updated = await adminApi.updatePolicies({
        freshness_threshold_seconds: Number(freshness),
        collector_batch_size: Number(batchSize),
        collector_max_pages_per_job: Number(maxPages),
        collector_max_concurrent_jobs: Number(maxConcurrent),
        history_retention_days: Number(retentionDays),
        retention_batch_size: Number(retentionBatch),
        allow_live_refresh_for_paid_tiers: allowLivePaid,
        discovery_feed_page_size: Number(discoveryPageSize),
        discovery_prioritize_active: prioritizeActive,
        discovery_prioritize_media: prioritizeMedia,
        discovery_prioritize_recent: prioritizeRecent,
        discovery_prioritize_scored: prioritizeScored,
        discovery_diversity_enabled: diversityEnabled,
        notes: notes.trim() || null,
      });
      setPolicy(updated);
      setMessage("Đã cập nhật chính sách Collector & Retention và ghi nhận nhật ký Audit.");
    } catch (err) {
      setMessage(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Cập nhật chính sách thất bại.");
    } finally {
      setSaving(false);
    }
  };

  const handleRunRetention = async (dryRun: boolean) => {
    setRunningRetention(true);
    setMessage(null);
    try {
      const report = await adminApi.runRetention(dryRun);
      setRetentionReport(report);
      setMessage(
        dryRun
          ? "Đã chạy Retention Dry-Run an toàn (không xóa bản ghi)."
          : "Đã thực thi Retention Cleanup theo giới hạn batch an toàn.",
      );
    } catch (err) {
      setMessage(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Thực thi Retention thất bại.");
    } finally {
      setRunningRetention(false);
    }
  };

  if (authLoading) {
    return (
      <div className="flex h-48 items-center justify-center text-xs text-zinc-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang xác thực quyền Admin...
      </div>
    );
  }

  if (!admin) {
    return (
      <div className="rounded-xl border border-zinc-200 bg-white p-8 text-center space-y-3">
        <h1 className="text-base font-semibold text-zinc-950">Yêu cầu đăng nhập Quản trị viên</h1>
        <Link
          href="/login"
          className="inline-flex rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800"
        >
          Đăng nhập Admin
        </Link>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-lg font-semibold text-zinc-950">Chính sách Collector, Freshness & Retention</h1>
        <p className="text-xs text-zinc-500">
          Quản trị tham số vận hành thu thập dữ liệu, thời hạn lưu trữ lịch sử và kích hoạt dọn dẹp theo cơ chế fail-closed.
        </p>
      </div>

      {message && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {message}
        </div>
      )}

      {busy && !policy ? (
        <div className="flex h-36 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải cấu hình...
        </div>
      ) : (
        <div className="grid gap-6 lg:grid-cols-3">
          <form
            onSubmit={handleSave}
            className="lg:col-span-2 rounded-xl border border-zinc-200 bg-white p-5 space-y-4"
          >
            <div className="flex items-center justify-between border-b border-zinc-100 pb-3">
              <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
                <Sliders className="h-4 w-4" /> Tham số Policy ({policy?.policy_key ?? "default"})
              </h2>
              {policy && (
                <span className="text-[11px] text-zinc-500">
                  Cập nhật gần nhất: {new Date(policy.updated_at).toLocaleString("vi-VN")}
                </span>
              )}
            </div>

            <div className="grid gap-4 sm:grid-cols-2">
              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Freshness Threshold (giây, 60–2.592.000)</span>
                <input
                  type="number"
                  min={60}
                  max={2592000}
                  value={freshness}
                  onChange={(e) => setFreshness(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Collector Batch Size (1–500)</span>
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={batchSize}
                  onChange={(e) => setBatchSize(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Max Pages / Job (1–5)</span>
                <input
                  type="number"
                  min={1}
                  max={5}
                  value={maxPages}
                  onChange={(e) => setMaxPages(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Max Concurrent Jobs (1–16)</span>
                <input
                  type="number"
                  min={1}
                  max={16}
                  value={maxConcurrent}
                  onChange={(e) => setMaxConcurrent(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">History Retention (ngày, 1–3650)</span>
                <input
                  type="number"
                  min={1}
                  max={3650}
                  value={retentionDays}
                  onChange={(e) => setRetentionDays(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Retention Batch Size (1–500)</span>
                <input
                  type="number"
                  min={1}
                  max={500}
                  value={retentionBatch}
                  onChange={(e) => setRetentionBatch(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>

              <label className="space-y-1 text-xs">
                <span className="font-medium text-zinc-700">Discovery Feed Page Size (5–50)</span>
                <input
                  type="number"
                  min={5}
                  max={50}
                  value={discoveryPageSize}
                  onChange={(e) => setDiscoveryPageSize(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs tabular-nums"
                  required
                />
              </label>
            </div>

            <div className="space-y-2 rounded-lg border border-zinc-200 bg-zinc-50 p-3.5">
              <div className="text-xs font-semibold text-zinc-900">
                Cấu hình Smart Randomization (Discovery Feed)
              </div>
              <div className="grid gap-2 sm:grid-cols-2 text-xs">
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={prioritizeActive}
                    onChange={(e) => setPrioritizeActive(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-300"
                  />
                  <span>Ưu tiên quảng cáo đang hoạt động</span>
                </label>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={prioritizeMedia}
                    onChange={(e) => setPrioritizeMedia(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-300"
                  />
                  <span>Ưu tiên quảng cáo có ảnh / video</span>
                </label>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={prioritizeRecent}
                    onChange={(e) => setPrioritizeRecent(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-300"
                  />
                  <span>Ưu tiên quảng cáo cập nhật gần đây</span>
                </label>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={prioritizeScored}
                    onChange={(e) => setPrioritizeScored(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-300"
                  />
                  <span>Tận dụng Scaling Score / Burst Index</span>
                </label>
                <label className="flex items-center gap-2 sm:col-span-2">
                  <input
                    type="checkbox"
                    checked={diversityEnabled}
                    onChange={(e) => setDiversityEnabled(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-300"
                  />
                  <span>Phân tán Fanpage &amp; tách creative tương tự không đứng liền nhau</span>
                </label>
              </div>
            </div>

            <label className="flex items-center gap-2 rounded-lg border border-zinc-200 bg-zinc-50 px-3 py-2.5 text-xs">
              <input
                type="checkbox"
                checked={allowLivePaid}
                onChange={(e) => setAllowLivePaid(e.target.checked)}
                className="h-4 w-4 rounded border-zinc-300"
              />
              <span className="text-zinc-800">
                Cho phép Paid Tiers yêu cầu làm mới dữ liệu trực tiếp (vẫn tuân thủ cờ môi trường <code className="font-mono">ADS_LIVE_REQUESTS_ENABLED</code>)
              </span>
            </label>

            <label className="block space-y-1 text-xs">
              <span className="font-medium text-zinc-700">Ghi chú thay đổi (Audit Note)</span>
              <textarea
                rows={2}
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
                placeholder="Lý do điều chỉnh chính sách..."
                className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-xs"
              />
            </label>

            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
            >
              {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
              Lưu chính sách
            </button>
          </form>

          <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
              <ShieldAlert className="h-4 w-4" /> Thực thi Retention Cleanup
            </h2>
            <p className="text-xs text-zinc-500">
              Luôn chạy <strong className="text-zinc-800">Dry-Run</strong> trước để kiểm đếm bản ghi quá hạn. Chế độ xóa thực tế chỉ hoạt động khi biến môi trường{" "}
              <code className="font-mono">ADS_RETENTION_CLEANUP_ENABLED=true</code>.
            </p>

            <div className="flex flex-col gap-2">
              <button
                type="button"
                disabled={runningRetention}
                onClick={() => void handleRunRetention(true)}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-950 hover:bg-zinc-50 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" /> Chạy Retention Dry-Run
              </button>
              <button
                type="button"
                disabled={runningRetention}
                onClick={() => void handleRunRetention(false)}
                className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-zinc-950 px-3 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
              >
                <Play className="h-3.5 w-3.5" /> Thực thi Retention (Gated)
              </button>
            </div>

            {retentionReport && (
              <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs space-y-1.5 tabular-nums">
                <div className="font-semibold text-zinc-900">
                  Kết quả ({retentionReport.dry_run ? "DRY-RUN" : "EXECUTED"})
                </div>
                <div className="flex justify-between">
                  <span className="text-zinc-500">Ads xóa / đủ điều kiện:</span>
                  <span className="font-medium">{retentionReport.ads_deleted}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-zinc-500">Sources cách ly:</span>
                  <span className="font-medium">{retentionReport.sources_quarantined}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-zinc-500">Estimates vô hiệu hóa:</span>
                  <span className="font-medium">{retentionReport.estimates_invalidated}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-zinc-500">Analytics vô hiệu hóa:</span>
                  <span className="font-medium">{retentionReport.analytics_invalidated}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-zinc-500">Còn dữ liệu tồn:</span>
                  <span className="font-medium">{retentionReport.has_more_work ? "Có" : "Không"}</span>
                </div>
              </div>
            )}
          </section>
        </div>
      )}
    </div>
  );
}

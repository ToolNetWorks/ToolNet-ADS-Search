"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Activity, Cpu, Database, Download, Loader2, Server, Sparkles, Users, Wallet } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { AdminCollectorJobSummary, AdminOverviewStats } from "@/types/admin";

function collectorStatusClass(status: string): string {
  if (["completed", "succeeded", "success"].includes(status.toLowerCase())) {
    return "border-green-200 bg-green-50 text-green-700";
  }
  if (["failed", "error", "cancelled"].includes(status.toLowerCase())) {
    return "border-red-200 bg-red-50 text-red-700";
  }
  return "border-amber-200 bg-amber-50 text-amber-700";
}

export function AdminOverviewPanel() {
  const { admin, loading: authLoading } = useAdminAuth();
  const [stats, setStats] = useState<AdminOverviewStats | null>(null);
  const [jobs, setJobs] = useState<AdminCollectorJobSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!admin) return;
    setBusy(true);
    setErrorMsg(null);
    Promise.all([adminApi.getOverview(), adminApi.listCollectorJobs()])
      .then(([ov, jb]) => {
        setStats(ov);
        setJobs(jb.slice(0, 10));
      })
      .catch((err) => {
        setErrorMsg(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Không thể tải thống kê Admin.");
      })
      .finally(() => setBusy(false));
  }, [admin]);

  if (authLoading) {
    return (
      <div className="flex h-48 items-center justify-center text-xs text-zinc-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang kiểm tra quyền Admin...
      </div>
    );
  }

  if (!admin) {
    return (
      <div className="rounded-xl border border-zinc-200 bg-white p-8 text-center space-y-3">
        <h1 className="text-base font-semibold text-zinc-950">Yêu cầu xác thực Quản trị viên</h1>
        <p className="text-xs text-zinc-500">
          Chỉ tài khoản có vai trò <code className="font-mono">admin</code> mới được truy cập bảng điều khiển vận hành.
        </p>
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
        <h1 className="text-lg font-semibold text-zinc-950">Tổng quan Vận hành & Tách biệt Hạn mức</h1>
        <p className="text-xs text-zinc-500">
          Dữ liệu usage khách hàng được tách bạch khỏi quota/request thực tới Gateway, AI Vision và lượt tải CDN phía client.
        </p>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {busy && !stats ? (
        <div className="flex h-40 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải dữ liệu...
        </div>
      ) : (
        stats && (
          <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-xl border border-zinc-200 bg-white p-4">
                <div className="flex items-center gap-1.5 text-xs text-zinc-500">
                  <Users className="h-4 w-4 text-blue-600" /> Users / Tenants
                </div>
                <div className="mt-2 text-2xl font-bold tabular-nums">
                  {stats.total_users} / {stats.total_tenants}
                </div>
              </div>
              <div className="rounded-xl border border-zinc-200 bg-white p-4">
                <div className="flex items-center gap-1.5 text-xs text-zinc-500">
                  <Activity className="h-4 w-4 text-green-600" /> Gói đang hoạt động
                </div>
                <div className="mt-2 text-2xl font-bold tabular-nums">{stats.active_subscriptions}</div>
              </div>
              <div className="rounded-xl border border-zinc-200 bg-white p-4">
                <div className="flex items-center gap-1.5 text-xs text-zinc-500">
                  <Wallet className="h-4 w-4 text-orange-600" /> Tổng doanh thu đã khớp
                </div>
                <div className="mt-2 text-2xl font-bold tabular-nums">
                  {new Intl.NumberFormat("vi-VN").format(Number(stats.paid_revenue_total))}
                </div>
              </div>
              <div className="rounded-xl border border-zinc-200 bg-white p-4">
                <div className="flex items-center gap-1.5 text-xs text-zinc-500">
                  <Server className="h-4 w-4 text-purple-600" /> Upstream / AI thực hôm nay
                </div>
                <div className="mt-2 text-2xl font-bold tabular-nums">
                  {stats.upstream_requests_today} / {stats.ai_requests_today}
                </div>
              </div>
            </div>

            <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
              <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
                  <Database className="h-4 w-4 text-[#0866FF]" />
                  Kho ADS dùng chung &amp; Discovery Feed Engine (Số liệu thực DB)
                </h2>
                <span className="inline-flex items-center gap-1 rounded-full bg-blue-50 px-2.5 py-0.5 text-[11px] font-medium text-blue-700">
                  <Sparkles className="h-3 w-3" /> Shared Warehouse Live Telemetry
                </span>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs tabular-nums">
                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="text-[11px] text-zinc-500">Tổng ADS unique trong kho</div>
                  <div className="mt-1 text-xl font-bold text-zinc-950">
                    {stats.shared_warehouse.total_unique_ads}
                  </div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">
                    Đang chạy: {stats.shared_warehouse.active_ads_count} • Mới hôm nay: {stats.shared_warehouse.new_ads_today}
                  </div>
                </div>

                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="text-[11px] text-zinc-500">Fanpage đã thu thập</div>
                  <div className="mt-1 text-xl font-bold text-zinc-950">
                    {stats.shared_warehouse.total_fanpages_collected}
                  </div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">
                    Không trùng lặp theo (platform, library_id)
                  </div>
                </div>

                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="text-[11px] text-zinc-500">Phân loại Media công khai</div>
                  <div className="mt-1 text-xl font-bold text-zinc-950">
                    {stats.shared_warehouse.ads_with_image_count} ảnh / {stats.shared_warehouse.ads_with_video_count} video
                  </div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">
                    Số ADS có creative media hợp lệ trong kho
                  </div>
                </div>

                <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                  <div className="text-[11px] text-zinc-500">Lượt hiển thị Discovery Feed</div>
                  <div className="mt-1 text-xl font-bold text-zinc-950">
                    {stats.shared_warehouse.discovery_feed_serves_today} hôm nay ({stats.shared_warehouse.discovery_feed_serves_total} tổng)
                  </div>
                  <div className="mt-0.5 text-[11px] text-zinc-500">
                    Phục vụ 0 chi phí Gateway / AI
                  </div>
                </div>
              </div>

              <div className="grid gap-3 sm:grid-cols-2 text-xs tabular-nums">
                <div className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50/50 px-3.5 py-2.5">
                  <span className="text-zinc-700 font-medium">Request phục vụ từ Cache / Kho Local</span>
                  <span className="font-bold text-emerald-800">
                    {stats.shared_warehouse.local_cache_requests_today} hôm nay / {stats.shared_warehouse.local_cache_requests_total} tổng
                  </span>
                </div>
                <div className="flex items-center justify-between rounded-lg border border-blue-200 bg-blue-50/50 px-3.5 py-2.5">
                  <span className="text-zinc-700 font-medium">Request gọi Gateway thật (Upstream)</span>
                  <span className="font-bold text-blue-800">
                    {stats.shared_warehouse.gateway_requests_today} hôm nay / {stats.shared_warehouse.gateway_requests_total} tổng
                  </span>
                </div>
              </div>
            </section>

            <div className="grid gap-4 lg:grid-cols-2">
              <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
                  <Cpu className="h-4 w-4" /> Lượt tiêu thụ khách hàng hôm nay (UTC)
                </h2>
                <div className="divide-y divide-zinc-100 text-xs">
                  {Object.entries(stats.customer_operations_today).length > 0 ? (
                    Object.entries(stats.customer_operations_today).map(([op, count]) => (
                      <div key={op} className="flex justify-between py-2">
                        <span className="font-mono text-zinc-700">{op}</span>
                        <span className="font-semibold tabular-nums">{count}</span>
                      </div>
                    ))
                  ) : (
                    <div className="py-2 text-zinc-500">Chưa có lượt tiêu thụ nào trong ngày hôm nay.</div>
                  )}
                </div>
                <p className="text-[11px] text-zinc-500">{stats.quota_separation_note}</p>
              </section>

              <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
                <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
                  <Download className="h-4 w-4" /> Thống kê tải media ADS (TASK 04.4)
                </h2>
                <div className="grid grid-cols-3 gap-2 text-xs tabular-nums">
                  <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                    <div className="text-[11px] text-zinc-500">Cấp quyền / Redirect</div>
                    <div className="mt-1 text-lg font-bold">
                      {stats.media_download_stats.authorized_requests_granted}
                    </div>
                  </div>
                  <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                    <div className="text-[11px] text-zinc-500">Client hoàn thành</div>
                    <div className="mt-1 text-lg font-bold">
                      {stats.media_download_stats.reported_client_completions}
                    </div>
                  </div>
                  <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                    <div className="text-[11px] text-zinc-500">Từ chối trước cấp quyền</div>
                    <div className="mt-1 text-lg font-bold">
                      {stats.media_download_stats.rejected_before_authorization}
                    </div>
                  </div>
                </div>
                <p className="text-[11px] text-zinc-500">{stats.media_download_stats.counts_note}</p>
              </section>
            </div>

            <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
              <h2 className="text-sm font-semibold text-zinc-950">Tiến trình Collector gần đây ({jobs.length})</h2>
              {jobs.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-zinc-200 text-zinc-500">
                        <th className="py-2 pr-4">Provider</th>
                        <th className="py-2 pr-4">Operation</th>
                        <th className="py-2 pr-4">Trạng thái</th>
                        <th className="py-2 pr-4">Nhận / Thêm / Cập nhật</th>
                        <th className="py-2">Error code</th>
                      </tr>
                    </thead>
                    <tbody>
                      {jobs.map((j) => (
                        <tr key={j.job_id} className="border-b border-zinc-100">
                          <td className="py-2 pr-4 font-mono">{j.provider}</td>
                          <td className="py-2 pr-4">{j.operation}</td>
                          <td className="py-2 pr-4">
                            <span className={`inline-flex rounded-full border px-2 py-0.5 font-medium ${collectorStatusClass(j.status)}`}>
                              {j.status}
                            </span>
                          </td>
                          <td className="py-2 pr-4 tabular-nums">
                            {j.records_received} / {j.records_inserted} / {j.records_updated}
                          </td>
                          <td className="py-2 font-mono text-zinc-500">{j.error_code ?? "—"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="text-xs text-zinc-500">Chưa có collector job nào được ghi nhận.</div>
              )}
            </section>
          </>
        )
      )}
    </div>
  );
}

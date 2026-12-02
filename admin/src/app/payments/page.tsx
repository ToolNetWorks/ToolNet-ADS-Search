"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Loader2, RefreshCw, Wallet, Webhook } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { AdminPaymentSummary, AdminWebhookSummary } from "@/types/admin";

function eventStatusClass(status: string): string {
  const normalized = status.toLowerCase();
  if (["paid", "succeeded", "completed", "processed"].includes(normalized)) {
    return "border-green-200 bg-green-50 text-green-700";
  }
  if (["failed", "rejected", "error"].includes(normalized)) {
    return "border-red-200 bg-red-50 text-red-700";
  }
  return "border-amber-200 bg-amber-50 text-amber-700";
}

export default function AdminPaymentsPage() {
  const { admin, loading: authLoading } = useAdminAuth();
  const [payments, setPayments] = useState<AdminPaymentSummary[]>([]);
  const [webhooks, setWebhooks] = useState<AdminWebhookSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadData = () => {
    setBusy(true);
    setErrorMsg(null);
    Promise.all([adminApi.listPayments(), adminApi.listWebhooks()])
      .then(([pm, wh]) => {
        setPayments(pm);
        setWebhooks(wh);
      })
      .catch((err) => {
        setErrorMsg(
          err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Không tải được dữ liệu thanh toán & webhook.",
        );
      })
      .finally(() => setBusy(false));
  };

  useEffect(() => {
    if (!admin) return;
    loadData();
  }, [admin]);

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
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Sổ cái Thanh toán & SePay Webhooks</h1>
          <p className="text-xs text-zinc-500">
            Hiển thị giao dịch thanh toán và sự kiện webhook đã ẩn toàn bộ token/secret xác thực.
          </p>
        </div>
        <button
          type="button"
          onClick={loadData}
          disabled={busy}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-950 hover:bg-zinc-50"
        >
          <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} /> Làm mới
        </button>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
          <Wallet className="h-4 w-4" /> Giao dịch thanh toán ({payments.length})
        </h2>
        {payments.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-zinc-200 text-zinc-500">
                  <th className="py-2 pr-4">Order Code</th>
                  <th className="py-2 pr-4">Tenant</th>
                  <th className="py-2 pr-4">Gói</th>
                  <th className="py-2 pr-4">Provider</th>
                  <th className="py-2 pr-4">Dự kiến / Thực nhận</th>
                  <th className="py-2 pr-4">Trạng thái</th>
                  <th className="py-2">Thời gian</th>
                </tr>
              </thead>
              <tbody>
                {payments.map((p) => (
                  <tr key={p.transaction_id} className="border-b border-zinc-100">
                    <td className="py-2 pr-4 font-mono font-medium">{p.order_code}</td>
                    <td className="py-2 pr-4">{p.tenant_name}</td>
                    <td className="py-2 pr-4 font-mono">{p.plan_code}</td>
                    <td className="py-2 pr-4">{p.provider}</td>
                    <td className="py-2 pr-4 tabular-nums">
                      {new Intl.NumberFormat("vi-VN").format(Number(p.amount_expected))} /{" "}
                      {p.amount_paid != null
                        ? new Intl.NumberFormat("vi-VN").format(Number(p.amount_paid))
                        : "—"}{" "}
                      {p.currency}
                    </td>
                    <td className="py-2 pr-4">
                      <span className={`inline-flex rounded-full border px-2 py-0.5 font-medium ${eventStatusClass(p.status)}`}>
                        {p.status}
                      </span>
                    </td>
                    <td className="py-2 text-zinc-500">
                      {new Date(p.created_at).toLocaleString("vi-VN")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-xs text-zinc-500">Chưa có giao dịch thanh toán nào được ghi nhận.</p>
        )}
      </section>

      <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
          <Webhook className="h-4 w-4" /> Sự kiện Webhook (Masked, {webhooks.length})
        </h2>
        {webhooks.length > 0 ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead>
                <tr className="border-b border-zinc-200 text-zinc-500">
                  <th className="py-2 pr-4">Event ID</th>
                  <th className="py-2 pr-4">Provider</th>
                  <th className="py-2 pr-4">Order Code</th>
                  <th className="py-2 pr-4">Trạng thái xử lý</th>
                  <th className="py-2 pr-4">Số tiền</th>
                  <th className="py-2 pr-4">Lý do lỗi</th>
                  <th className="py-2">Thời gian nhận</th>
                </tr>
              </thead>
              <tbody>
                {webhooks.map((w) => (
                  <tr key={w.webhook_id} className="border-b border-zinc-100">
                    <td className="py-2 pr-4 font-mono">{w.external_event_id}</td>
                    <td className="py-2 pr-4">{w.provider}</td>
                    <td className="py-2 pr-4 font-mono">{w.order_code ?? "—"}</td>
                    <td className="py-2 pr-4">
                      <span className={`inline-flex rounded-full border px-2 py-0.5 font-medium ${eventStatusClass(w.processing_status)}`}>
                        {w.processing_status}
                      </span>
                    </td>
                    <td className="py-2 pr-4 tabular-nums">
                      {w.amount_received != null
                        ? new Intl.NumberFormat("vi-VN").format(Number(w.amount_received))
                        : "—"}
                    </td>
                    <td className="py-2 pr-4 text-zinc-500">{w.error_reason ?? "—"}</td>
                    <td className="py-2 text-zinc-500">
                      {new Date(w.received_at).toLocaleString("vi-VN")}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-xs text-zinc-500">Chưa có sự kiện webhook nào được ghi nhận.</p>
        )}
      </section>
    </div>
  );
}

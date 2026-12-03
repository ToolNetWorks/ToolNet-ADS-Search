"use client";

import React, { useEffect, useState } from "react";
import { Check, CreditCard, Download, KeyRound, Loader2, Shield, Sparkles } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { formatNumeric, formatShortDate } from "@/lib/format";
import type {
  CheckoutOrderResponse,
  SessionSummary,
  SubscriptionPlanSummary,
} from "@/types/api";

const OPERATION_LABELS: Record<string, string> = {
  search: "Tìm kiếm ADS hàng ngày",
  image_recognition: "Nhận diện sản phẩm từ Ảnh",
  video_recognition: "Nhận diện Video / Reels",
  upstream_refresh: "Tìm dữ liệu mới",
  media_download: "Tải media ADS (authorized)",
};

export default function AccountPage() {
  const { authenticated, user, tenant, subscription, usage, refreshWorkspace } = useAuth();
  const [plans, setPlans] = useState<SubscriptionPlanSummary[]>([]);
  const [paymentEnabled, setPaymentEnabled] = useState(false);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [checkout, setCheckout] = useState<CheckoutOrderResponse | null>(null);
  const [fullName, setFullName] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    void customerApi.listPublicPlans().then(setPlans).catch(() => setPlans([]));
    void customerApi.getPaymentStatus().then((s) => setPaymentEnabled(s.enabled)).catch(() => setPaymentEnabled(false));
    if (authenticated) {
      setFullName(user?.full_name ?? "");
      void customerApi.listSessions().then(setSessions).catch(() => setSessions([]));
    }
  }, [authenticated, user]);

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!fullName.trim()) return;
    setBusy(true);
    setMessage(null);
    try {
      await customerApi.updateProfile(fullName.trim());
      await refreshWorkspace();
      setMessage("Đã cập nhật thông tin hồ sơ.");
    } catch (err) {
      setMessage(err instanceof ApiClientError ? err.message : "Lỗi cập nhật hồ sơ.");
    } finally {
      setBusy(false);
    }
  };

  const handleCheckout = async (planCode: string) => {
    setBusy(true);
    setMessage(null);
    try {
      const order = await customerApi.createCheckout(planCode);
      setCheckout(order);
    } catch (err) {
      setMessage(err instanceof ApiClientError ? err.message : "Không thể tạo đơn thanh toán.");
    } finally {
      setBusy(false);
    }
  };

  const handleExportPersonalData = async () => {
    try {
      const payload = await customerApi.exportPersonalData();
      const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "toolnet-personal-data-export.json";
      a.click();
      URL.revokeObjectURL(url);
    } catch {
      setMessage("Không thể xuất dữ liệu cá nhân.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5">
        <h1 className="text-lg font-semibold text-zinc-950">Tài khoản, hạn mức & gói sử dụng</h1>
        <p className="text-xs text-zinc-500">
          Mức sử dụng được theo dõi theo Workspace và ngày UTC. {!paymentEnabled && "Thanh toán tạm hoãn; liên hệ quản trị viên để được cấp gói và hạn mức."}
        </p>
      </div>

      {message && (
        <div className="rounded-lg border border-zinc-900 bg-zinc-900 px-4 py-2.5 text-xs font-medium text-white">
          {message}
        </div>
      )}

      {authenticated && user && (
        <div className="grid gap-6 lg:grid-cols-2">
          {/* Profile */}
          <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
            <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
              <Shield className="h-4 w-4" /> Thông tin tài khoản & GDPR
            </h2>
            <form onSubmit={(e) => void handleSaveProfile(e)} className="space-y-3 text-xs">
              <div>
                <label className="mb-1 block text-zinc-500">Email</label>
                <input disabled value={user.email} className="w-full rounded border border-zinc-200 bg-zinc-50 px-3 py-2 text-zinc-600" />
              </div>
              <div>
                <label className="mb-1 block text-zinc-500">Workspace</label>
                <input disabled value={tenant?.name ?? ""} className="w-full rounded border border-zinc-200 bg-zinc-50 px-3 py-2 text-zinc-600" />
              </div>
              <div>
                <label className="mb-1 block text-zinc-500">Họ tên</label>
                <input
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full rounded border border-zinc-300 bg-white px-3 py-2 text-zinc-950"
                />
              </div>
              <div className="flex flex-wrap gap-2">
                <button
                  type="submit"
                  disabled={busy}
                  className="rounded-lg bg-zinc-950 px-4 py-2 text-xs font-medium text-white hover:bg-zinc-800"
                >
                  Lưu thay đổi
                </button>
                <button
                  type="button"
                  onClick={() => void handleExportPersonalData()}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium hover:bg-zinc-50"
                >
                  <Download className="h-3.5 w-3.5" /> Xuất dữ liệu cá nhân (JSON)
                </button>
              </div>
            </form>

            <div className="border-t border-zinc-100 pt-3">
              <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold text-zinc-700">
                <KeyRound className="h-3.5 w-3.5" /> Phiên đăng nhập hoạt động ({sessions.length})
              </div>
              <div className="space-y-1.5">
                {sessions.map((s) => (
                  <div key={s.session_id} className="flex items-center justify-between rounded border border-zinc-200 px-2.5 py-1.5 text-[11px]">
                    <span className="truncate max-w-[240px] text-zinc-700">
                      {s.is_current ? "(Hiện tại) " : ""}
                      {s.user_agent ?? "Browser Session"}
                    </span>
                    <button
                      type="button"
                      onClick={() =>
                        void customerApi
                          .revokeSession(s.session_id)
                          .then(() => customerApi.listSessions().then(setSessions))
                      }
                      className="text-zinc-600 hover:text-zinc-950 underline"
                    >
                      Thu hồi
                    </button>
                  </div>
                ))}
              </div>
            </div>
          </section>

          {/* Daily Usage Quotas */}
          <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
            <div className="flex items-center justify-between">
              <h2 className="text-sm font-semibold text-zinc-950">Hạn mức sử dụng</h2>
              <span className="rounded border border-zinc-300 bg-zinc-50 px-2 py-0.5 text-xs font-medium">
                Gói: {subscription?.plan.display_name ?? "Chưa kích hoạt"} ({subscription?.status ?? "expired"})
              </span>
            </div>

            {usage ? (
              <div className="space-y-3">
                {usage.operations.map((op) => {
                  if (op.operation_kind === "upstream_refresh" && subscription?.plan.cycle_search_limit != null) return null;
                  const limit = op.cycle_limit ?? op.daily_limit;
                  const used = op.cycle_used ?? op.used_today;
                  const pct = limit ? Math.min(100, Math.round(used / limit * 100)) : 0;
                  return (
                    <div key={op.operation_kind} className="space-y-1">
                      <div className="flex justify-between text-xs">
                        <span className="text-zinc-700">
                          {OPERATION_LABELS[op.operation_kind] ?? op.operation_kind}
                        </span>
                        <span className="font-mono font-medium tabular-nums">
                          {used} / {limit ?? "Theo gói"}
                        </span>
                      </div>
                      {op.cycle_resets_at && limit != null && <p className="text-xs text-zinc-500">Còn {Math.max(0, limit - used)} lượt · Cấp lại {new Date(op.cycle_resets_at).toLocaleString("vi-VN")}</p>}
                      <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-100">
                        <div className="h-full bg-zinc-900" style={{ width: `${pct}%` }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div className="text-xs text-zinc-500">Không có thông tin usage khả dụng.</div>
            )}

            {subscription?.expires_at && (
              <div className="text-[11px] text-zinc-500">
                Hiệu lực tới: {formatShortDate(subscription.expires_at)} • {subscription.unlimited_fair_use_note}
              </div>
            )}
          </section>
        </div>
      )}

      {/* Configurable Subscription Plans */}
      <section className="space-y-3">
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-zinc-950">
          <CreditCard className="h-4 w-4" /> Các gói dịch vụ
        </h2>

        {plans.length > 0 ? (
          <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            {plans.map((p) => {
              const isCurrent = subscription?.plan.plan_code === p.plan_code && subscription.status === "active";
              return (
                <div key={p.plan_id} className="flex flex-col justify-between rounded-xl border border-zinc-200 bg-white p-5">
                  <div className="space-y-3">
                    <div className="flex items-center justify-between">
                      <h3 className="text-sm font-semibold text-zinc-950">{p.display_name}</h3>
                      {isCurrent && (
                        <span className="inline-flex items-center gap-1 rounded bg-zinc-950 px-2 py-0.5 text-[10px] font-medium text-white">
                          <Check className="h-3 w-3" /> Đang dùng
                        </span>
                      )}
                    </div>
                    <div className="text-xl font-bold text-zinc-950 tabular-nums">
                      {formatNumeric(p.price_amount)} {p.currency}
                      <span className="text-xs font-normal text-zinc-500"> / {p.billing_cycle_days} ngày</span>
                    </div>
                    <ul className="space-y-1.5 text-xs text-zinc-600 tabular-nums">
                      <li>• {p.cycle_search_limit != null ? `${p.cycle_search_limit} lượt tìm mỗi ${p.billing_cycle_days} ngày` : `Lượt tìm mỗi ngày: ${p.daily_search_limit ?? "Theo gói"}`}</li>
                      <li>• Ảnh/ngày: {p.daily_image_recognition_limit ?? "Fair-use"}</li>
                      <li>• Video/ngày: {p.daily_video_recognition_limit ?? "Fair-use"}</li>
                      <li>• Tải media/ngày: {p.daily_media_download_limit ?? "Fair-use"}</li>
                      <li>• Filter nâng cao: {p.can_use_advanced_filters ? "Có" : "Không"}</li>
                      <li>• Phân tích đối thủ: {p.can_use_competitor_analytics ? "Có" : "Không"}</li>
                      <li>• Campaign Builder: {p.can_use_campaign_builder ? "Có" : "Không"}</li>
                    </ul>
                  </div>

                  {paymentEnabled && authenticated && Number(p.price_amount) > 0 && (
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleCheckout(p.plan_code)}
                      className="mt-4 inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-zinc-950 px-3 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                    >
                      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Sparkles className="h-3.5 w-3.5" />}
                      Tạo đơn SePay
                    </button>
                  )}
                </div>
              );
            })}
          </div>
        ) : (
          <div className="rounded-xl border border-zinc-200 bg-white p-6 text-xs text-zinc-500">
            Chưa có gói dịch vụ công khai nào được cấu hình trong hệ thống. Admin cần cấu hình bảng giá trong Admin Console.
          </div>
        )}
      </section>

      {checkout && (
        <section className="rounded-xl border border-zinc-900 bg-zinc-950 p-5 text-white space-y-2">
          <div className="text-sm font-semibold">Đơn thanh toán SePay: {checkout.order_code}</div>
          <div className="text-xs text-zinc-300">
            Số tiền: <strong className="text-white">{formatNumeric(checkout.amount_expected)} {checkout.currency}</strong> • Hết hạn:{" "}
            {formatShortDate(checkout.expires_at)}
          </div>
          <div className="rounded border border-zinc-700 bg-zinc-900 px-3 py-2 font-mono text-xs">
            {checkout.payment_instruction}
          </div>
        </section>
      )}
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { FileText, Loader2, RefreshCw } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { AdminAuditLogEntry } from "@/types/admin";

export default function AdminAuditPage() {
  const { admin, loading: authLoading } = useAdminAuth();
  const [logs, setLogs] = useState<AdminAuditLogEntry[]>([]);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadLogs = () => {
    setBusy(true);
    setErrorMsg(null);
    adminApi
      .listAuditLogs()
      .then(setLogs)
      .catch((err) => {
        setErrorMsg(
          err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Không tải được nhật ký Audit.",
        );
      })
      .finally(() => setBusy(false));
  };

  useEffect(() => {
    if (!admin) return;
    loadLogs();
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
          <h1 className="text-lg font-semibold text-zinc-950">Nhật ký Audit Quản trị</h1>
          <p className="text-xs text-zinc-500">
            Ghi nhận bất biến toàn bộ thao tác thay đổi gói dịch vụ, benchmark, chính sách, người dùng và retention.
          </p>
        </div>
        <button
          type="button"
          onClick={loadLogs}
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
          <FileText className="h-4 w-4" /> Sự kiện Audit ({logs.length})
        </h2>

        {logs.length > 0 ? (
          <div className="space-y-3">
            {logs.map((entry) => (
              <article key={entry.audit_id} className="rounded-lg border border-zinc-200 p-4 space-y-2 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="rounded bg-zinc-950 px-2 py-0.5 font-mono text-[11px] font-medium text-white">
                      {entry.action}
                    </span>
                    <span className="font-mono text-zinc-700">
                      {entry.target_type}:{entry.target_id}
                    </span>
                  </div>
                  <span className="text-[11px] text-zinc-500">
                    {new Date(entry.created_at).toLocaleString("vi-VN")} • {entry.actor_email}
                  </span>
                </div>

                {(entry.before_state || entry.after_state) && (
                  <div className="grid gap-2 pt-1 md:grid-cols-2">
                    <div className="rounded border border-zinc-200 bg-zinc-50 p-2.5">
                      <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                        Before State
                      </div>
                      <pre className="max-h-36 overflow-auto font-mono text-[11px] text-zinc-700">
                        {entry.before_state ? JSON.stringify(entry.before_state, null, 2) : "null"}
                      </pre>
                    </div>
                    <div className="rounded border border-zinc-200 bg-zinc-50 p-2.5">
                      <div className="mb-1 text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                        After State
                      </div>
                      <pre className="max-h-36 overflow-auto font-mono text-[11px] text-zinc-700">
                        {entry.after_state ? JSON.stringify(entry.after_state, null, 2) : "null"}
                      </pre>
                    </div>
                  </div>
                )}
              </article>
            ))}
          </div>
        ) : (
          <p className="text-xs text-zinc-500">Chưa có bản ghi Audit nào.</p>
        )}
      </section>
    </div>
  );
}

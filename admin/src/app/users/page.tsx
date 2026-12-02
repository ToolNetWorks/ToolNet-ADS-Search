"use client";

import React, { useEffect, useState } from "react";
import { Loader2, Search, ShieldAlert, ShieldCheck } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { AdminUserSummary } from "@/types/admin";

export default function AdminUsersPage() {
  const { admin } = useAdminAuth();
  const [users, setUsers] = useState<AdminUserSummary[]>([]);
  const [search, setSearch] = useState("");
  const [assignCode, setAssignCode] = useState("pro");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const load = async (q = search) => {
    if (!admin) return;
    setBusy(true);
    try {
      setUsers(await adminApi.listUsers(q.trim() || undefined));
    } catch (err) {
      setNotice(err instanceof AdminApiError ? err.message : "Không thể tải danh sách user.");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void load("");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [admin]);

  const toggleStatus = async (u: AdminUserSummary) => {
    const next = u.status === "suspended" ? "active" : "suspended";
    try {
      await adminApi.updateUserStatus(u.user_id, next, `Admin status toggle to ${next}`);
      setNotice(`Đã chuyển ${u.email} sang trạng thái ${next}.`);
      await load();
    } catch (err) {
      setNotice(err instanceof AdminApiError ? err.message : "Lỗi cập nhật trạng thái.");
    }
  };

  const handleAssign = async (tenantId: string) => {
    try {
      await adminApi.assignPlan({
        tenant_id: tenantId,
        plan_code: assignCode,
        reason: "Admin console plan assignment",
      });
      setNotice(`Đã gán gói "${assignCode}" cho tenant.`);
      await load();
    } catch (err) {
      setNotice(err instanceof AdminApiError ? err.message : "Lỗi gán gói.");
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-200 bg-white p-5">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Quản trị Người dùng & Tenant</h1>
          <p className="text-xs text-zinc-500">Khóa/mở tài khoản, thu hồi phiên và gán gói dịch vụ có ghi nhật ký Audit.</p>
        </div>
        <div className="flex gap-2">
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Tìm theo email..."
            className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs"
          />
          <button
            type="button"
            onClick={() => void load(search)}
            className="inline-flex items-center gap-1 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white"
          >
            <Search className="h-3.5 w-3.5" /> Tìm
          </button>
        </div>
      </div>

      {notice && (
        <div className="rounded-lg border border-zinc-900 bg-zinc-900 px-4 py-2 text-xs text-white">
          {notice}
        </div>
      )}

      <div className="flex items-center gap-2 text-xs">
        <span className="text-zinc-600">Mã gói gán nhanh:</span>
        <input
          value={assignCode}
          onChange={(e) => setAssignCode(e.target.value)}
          className="w-32 rounded border border-zinc-300 bg-white px-2 py-1 font-mono text-xs"
        />
      </div>

      {busy ? (
        <div className="flex h-36 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải...
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <th className="px-4 py-3">Email / Tên</th>
                <th className="px-4 py-3">Workspace</th>
                <th className="px-4 py-3">Role / Trạng thái</th>
                <th className="px-4 py-3">Gói hiện tại</th>
                <th className="px-4 py-3 text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody>
              {users.map((u) => (
                <tr key={u.user_id} className="border-b border-zinc-100 last:border-0">
                  <td className="px-4 py-3">
                    <div className="font-semibold text-zinc-950">{u.email}</div>
                    <div className="text-[11px] text-zinc-500">{u.full_name}</div>
                  </td>
                  <td className="px-4 py-3">{u.tenant_name}</td>
                  <td className="px-4 py-3 font-mono">
                    {u.role} •{" "}
                    <span className={`rounded-full border px-2 py-0.5 font-sans font-medium ${u.status === "active" ? "border-green-200 bg-green-50 text-green-700" : "border-red-200 bg-red-50 text-red-700"}`}>
                      {u.status}
                    </span>
                  </td>
                  <td className="px-4 py-3 font-mono">{u.active_plan_code ?? "unsubscribed"}</td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => void handleAssign(u.tenant_id)}
                        className="rounded border border-zinc-300 bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-zinc-50"
                      >
                        Gán gói
                      </button>
                      <button
                        type="button"
                        onClick={() => void toggleStatus(u)}
                        className="inline-flex items-center gap-1 rounded border border-zinc-900 bg-zinc-950 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-zinc-800"
                      >
                        {u.status === "suspended" ? (
                          <>
                            <ShieldCheck className="h-3 w-3" /> Mở khóa
                          </>
                        ) : (
                          <>
                            <ShieldAlert className="h-3 w-3" /> Khóa
                          </>
                        )}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

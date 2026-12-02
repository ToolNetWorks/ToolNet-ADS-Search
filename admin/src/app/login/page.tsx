"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { Loader2, ShieldCheck } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";

export default function AdminLoginPage() {
  const router = useRouter();
  const { login } = useAdminAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErrorMsg(null);
    try {
      await login(email.trim(), password);
      router.push("/");
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Đăng nhập Admin thất bại.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto mt-12 max-w-md rounded-xl border border-zinc-200 bg-white p-6">
      <div className="flex items-center gap-2 text-zinc-950">
        <ShieldCheck className="h-5 w-5" />
        <h1 className="text-base font-semibold">Đăng nhập Admin Console</h1>
      </div>
      <p className="mt-1 text-xs text-zinc-500">
        Yêu cầu tài khoản role <code className="font-mono">admin</code>. Mọi thao tác đều ghi nhật ký Audit.
      </p>

      {errorMsg && (
        <div className="mt-4 rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
        <div>
          <label className="mb-1 block text-xs font-medium text-zinc-700">Email Admin</label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-zinc-700">Mật khẩu</label>
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm"
          />
        </div>
        <button
          type="submit"
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-zinc-950 px-4 py-2.5 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
        >
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          Xác thực Admin
        </button>
      </form>
    </div>
  );
}

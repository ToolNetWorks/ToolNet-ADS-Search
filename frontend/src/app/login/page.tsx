"use client";

import React, { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Loader2, LogIn } from "lucide-react";
import { safeInternalPath, useAuth } from "@/context/AuthContext";
import { ApiClientError } from "@/lib/api";

export default function LoginPage() {
  const router = useRouter();
  const { login } = useAuth();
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
      const requested = new URLSearchParams(window.location.search).get("next");
      router.push(safeInternalPath(requested) ?? "/");
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Đăng nhập thất bại.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto mt-10 max-w-md rounded-xl border border-zinc-200 bg-white p-6 shadow-xs">
      <h1 className="text-lg font-semibold text-zinc-950">Đăng nhập Workspace</h1>
      <p className="mt-1 text-xs text-zinc-500">Truy cập ToolNet ADS Intelligence Suite</p>

      {errorMsg && (
        <div className="mt-4 rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      <form onSubmit={(e) => void handleSubmit(e)} className="mt-5 space-y-4">
        <div>
          <label className="mb-1 block text-xs font-medium text-zinc-700">Email</label>
          <input
            type="email"
            required
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm focus:border-zinc-900 focus:outline-none"
          />
        </div>
        <div>
          <label className="mb-1 block text-xs font-medium text-zinc-700">Mật khẩu</label>
          <input
            type="password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm focus:border-zinc-900 focus:outline-none"
          />
        </div>
        <button
          type="submit"
          disabled={busy}
          className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-zinc-950 px-4 py-2.5 text-sm font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
        >
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <LogIn className="h-4 w-4" />}
          Đăng nhập
        </button>
      </form>

      <p className="mt-4 text-center text-xs text-zinc-500">
        Chưa có tài khoản?{" "}
        <Link href="/register" className="font-semibold text-zinc-950 hover:underline">
          Đăng ký miễn phí
        </Link>
      </p>
    </div>
  );
}

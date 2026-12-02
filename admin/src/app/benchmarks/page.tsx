"use client";

import React, { useEffect, useState } from "react";
import { Ban, Loader2, Plus } from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";
import { adminApi, AdminApiError } from "@/lib/api";
import type { BenchmarkSummary } from "@/types/admin";

export default function AdminBenchmarksPage() {
  const { admin } = useAdminAuth();
  const [items, setItems] = useState<BenchmarkSummary[]>([]);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const [kind, setKind] = useState<BenchmarkSummary["kind"]>("cpm");
  const [geo, setGeo] = useState("country:VN");
  const [currency, setCurrency] = useState("USD");
  const [lower, setLower] = useState("2.00");
  const [base, setBase] = useState("4.00");
  const [upper, setUpper] = useState("6.00");
  const [sourceRef, setSourceRef] = useState("");
  const [methodology, setMethodology] = useState("");
  const [verified, setVerified] = useState(true);

  const load = async () => {
    if (!admin) return;
    setBusy(true);
    try {
      setItems(await adminApi.listBenchmarks());
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [admin]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setNotice(null);
    const now = new Date();
    const nextYear = new Date(now.getTime() + 180 * 86400 * 1000);
    const needsCurrency = kind === "cpm" || kind === "cpc" || kind === "cost_per_conversation";
    try {
      const res = await adminApi.createBenchmark({
        kind,
        geographic_scope: geo.trim(),
        platform: "meta",
        currency: needsCurrency ? currency.trim().toUpperCase() : null,
        rate_unit: "fraction",
        lower_bound: lower,
        base_value: base || null,
        upper_bound: upper,
        valid_from: now.toISOString(),
        valid_until: nextYear.toISOString(),
        source_reference: sourceRef.trim(),
        methodology: methodology.trim(),
        benchmark_version: "v1.0",
        configuration_version: new Date().toISOString().slice(0, 10),
        verified,
      });
      setNotice(
        `Đã thêm benchmark (${res.benchmark.kind}) • Đã vô hiệu hóa ${res.estimates_invalidated} estimates & ${res.analytics_invalidated} analytics cũ.`,
      );
      setSourceRef("");
      setMethodology("");
      await load();
    } catch (err) {
      setNotice(err instanceof AdminApiError ? `${err.code}: ${err.message}` : "Lỗi lưu benchmark.");
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      const res = await adminApi.revokeBenchmark(id, "Revoked via Admin Console");
      setNotice(
        `Đã thu hồi benchmark • Vô hiệu hóa ${res.estimates_invalidated} estimates & ${res.analytics_invalidated} analytics phụ thuộc.`,
      );
      await load();
    } catch (err) {
      setNotice(err instanceof AdminApiError ? err.message : "Không thể thu hồi benchmark.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Benchmark Database CRUD (TASK 11.1 / TASK 18)</h1>
          <p className="text-xs text-zinc-500">
            Mọi thay đổi hoặc thu hồi benchmark tự động vô hiệu hóa kết quả ước tính phụ thuộc (`is_valid = false`) và lưu Audit trail.
          </p>
        </div>

        <form onSubmit={(e) => void handleCreate(e)} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4 text-xs">
          <select value={kind} onChange={(e) => setKind(e.target.value as BenchmarkSummary["kind"])} className="rounded-lg border border-zinc-300 px-3 py-2">
            <option value="cpm">CPM</option>
            <option value="frequency">Frequency</option>
            <option value="ctr">CTR (fraction)</option>
            <option value="conversation_rate">Conversation Rate (fraction)</option>
            <option value="cpc">CPC</option>
            <option value="cost_per_conversation">Cost per Conversation</option>
          </select>
          <input value={geo} onChange={(e) => setGeo(e.target.value)} placeholder="country:VN" className="rounded-lg border border-zinc-300 px-3 py-2 font-mono" />
          <input value={currency} onChange={(e) => setCurrency(e.target.value)} placeholder="USD / VND" className="rounded-lg border border-zinc-300 px-3 py-2 font-mono" />
          <div className="flex gap-1">
            <input value={lower} onChange={(e) => setLower(e.target.value)} placeholder="Low" className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2" />
            <input value={base} onChange={(e) => setBase(e.target.value)} placeholder="Base" className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2" />
            <input value={upper} onChange={(e) => setUpper(e.target.value)} placeholder="High" className="w-1/3 rounded-lg border border-zinc-300 px-2 py-2" />
          </div>
          <input required value={sourceRef} onChange={(e) => setSourceRef(e.target.value)} placeholder="Nguồn tham chiếu đã xác minh..." className="sm:col-span-2 rounded-lg border border-zinc-300 px-3 py-2" />
          <input required value={methodology} onChange={(e) => setMethodology(e.target.value)} placeholder="Phương pháp & phạm vi đo..." className="sm:col-span-2 rounded-lg border border-zinc-300 px-3 py-2" />
          <div className="sm:col-span-2 lg:col-span-4 flex items-center justify-between">
            <label className="inline-flex items-center gap-1.5 text-xs">
              <input type="checkbox" checked={verified} onChange={(e) => setVerified(e.target.checked)} className="accent-zinc-950" />
              Đánh dấu đã xác minh (Verified)
            </label>
            <button
              type="submit"
              disabled={!admin}
              className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-950 px-4 py-2 font-medium text-white hover:bg-zinc-800"
            >
              <Plus className="h-3.5 w-3.5" /> Lưu Benchmark
            </button>
          </div>
        </form>
      </div>

      {notice && <div className="rounded-lg bg-zinc-900 px-4 py-2 text-xs text-white">{notice}</div>}

      {busy ? (
        <div className="flex h-36 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải...
        </div>
      ) : (
        <div className="overflow-x-auto rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <th className="px-4 py-3">Loại / Scope</th>
                <th className="px-4 py-3">Low / Base / High</th>
                <th className="px-4 py-3">Nguồn tham chiếu</th>
                <th className="px-4 py-3">Trạng thái</th>
                <th className="px-4 py-3 text-right">Thu hồi</th>
              </tr>
            </thead>
            <tbody>
              {items.map((b) => (
                <tr key={b.benchmark_id} className="border-b border-zinc-100 last:border-0">
                  <td className="px-4 py-3 font-mono">
                    {b.kind} • {b.geographic_scope} {b.currency ? `(${b.currency})` : ""}
                  </td>
                  <td className="px-4 py-3 tabular-nums">
                    {b.lower_bound} / {b.base_value ?? "mid"} / {b.upper_bound}
                  </td>
                  <td className="px-4 py-3 max-w-xs truncate">{b.source_reference}</td>
                  <td className="px-4 py-3 font-mono">
                    {b.is_revoked ? "REVOKED" : b.verified ? "VERIFIED" : "UNVERIFIED"}
                  </td>
                  <td className="px-4 py-3 text-right">
                    {!b.is_revoked && (
                      <button
                        type="button"
                        onClick={() => void handleRevoke(b.benchmark_id)}
                        className="inline-flex items-center gap-1 rounded border border-zinc-300 bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-zinc-50"
                      >
                        <Ban className="h-3 w-3" /> Thu hồi
                      </button>
                    )}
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

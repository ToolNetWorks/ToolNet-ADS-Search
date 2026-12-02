"use client";

import React, { useState } from "react";
import { Globe, Loader2, Store } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import type { DomainAnalysisResult, FanpageAnalysisResult } from "@/types/api";

export default function CompetitorsPage() {
  const { authenticated, subscription } = useAuth();
  const [mode, setMode] = useState<"domain" | "fanpage">("domain");
  const [query, setQuery] = useState("");
  const [domainResult, setDomainResult] = useState<DomainAnalysisResult | null>(null);
  const [fanpageResult, setFanpageResult] = useState<FanpageAnalysisResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const entitled = subscription?.plan.can_use_competitor_analytics ?? false;

  const handleAnalyze = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!authenticated || !query.trim()) return;
    setBusy(true);
    setErrorMsg(null);
    setDomainResult(null);
    setFanpageResult(null);
    try {
      if (mode === "domain") {
        const res = await customerApi.analyzeDomain(query.trim());
        setDomainResult(res);
      } else {
        const res = await customerApi.analyzeFanpage(query.trim());
        setFanpageResult(res);
      }
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Không thể phân tích đối thủ.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-semibold text-zinc-950">Phân tích Domain & Fanpage đối thủ</h1>
            <p className="text-xs text-zinc-500">
              Thống kê chỉ dựa trên quảng cáo hợp lệ đã lưu nội bộ (TASK 08); không khẳng định cùng chủ sở hữu chỉ vì dùng chung domain.
            </p>
          </div>
          <div className="inline-flex rounded-lg border border-zinc-200 bg-zinc-100 p-1">
            <button
              type="button"
              onClick={() => setMode("domain")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                mode === "domain" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
              }`}
            >
              <Globe className="h-3.5 w-3.5" /> Domain
            </button>
            <button
              type="button"
              onClick={() => setMode("fanpage")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium ${
                mode === "fanpage" ? "bg-white text-zinc-950 shadow-xs" : "text-zinc-600"
              }`}
            >
              <Store className="h-3.5 w-3.5" /> Fanpage
            </button>
          </div>
        </div>

        {authenticated && !entitled && (
          <div className="rounded-lg border border-zinc-300 bg-zinc-50 p-3 text-xs text-zinc-800">
            Gói hiện tại chưa mở khóa Phân tích đối thủ (cần gói có quyền <code className="font-mono">can_use_competitor_analytics</code>).
          </div>
        )}

        <form onSubmit={(e) => void handleAnalyze(e)} className="flex flex-col gap-2 sm:flex-row">
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={mode === "domain" ? "Nhập domain hoặc URL landing (VD: shop.brand.vn)..." : "Nhập Page ID hoặc tên Fanpage..."}
            className="flex-1 rounded-lg border border-zinc-300 px-3 py-2 text-sm focus:border-zinc-900 focus:outline-none"
          />
          <button
            type="submit"
            disabled={busy || !authenticated}
            className="inline-flex items-center justify-center gap-2 rounded-lg bg-zinc-950 px-5 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            Phân tích
          </button>
        </form>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {domainResult && (
        <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
          <h2 className="text-base font-semibold text-zinc-950">
            Domain: {domainResult.registrable_domain}
          </h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-xs tabular-nums">
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Tổng ADS quan sát</div>
              <div className="text-lg font-semibold">{domainResult.total_observed_ads}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Active / Stopped</div>
              <div className="text-lg font-semibold">
                {domainResult.active_ads} / {domainResult.stopped_ads}
              </div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Mới 5 ngày</div>
              <div className="text-lg font-semibold">{domainResult.new_ads_5d}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Nhóm Creative</div>
              <div className="text-lg font-semibold">{domainResult.creative_group_count}</div>
            </div>
          </div>
          {domainResult.linked_fanpages.length > 0 && (
            <div>
              <div className="mb-2 text-xs font-semibold text-zinc-700">Fanpage liên kết domain này</div>
              <div className="space-y-1.5">
                {domainResult.linked_fanpages.map((fp) => (
                  <div key={`${fp.platform}:${fp.page_id}`} className="flex items-center justify-between rounded border border-zinc-200 px-3 py-2 text-xs">
                    <span className="font-medium text-zinc-900">{fp.page_name || fp.page_id}</span>
                    <span className="tabular-nums text-zinc-500">
                      {fp.observed_ads} ads ({fp.active_ads} active)
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}
          <div className="text-[11px] text-zinc-500">{domainResult.disclaimer}</div>
        </section>
      )}

      {fanpageResult && (
        <section className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
          <h2 className="text-base font-semibold text-zinc-950">
            Fanpage: {fanpageResult.page_name} ({fanpageResult.page_id})
          </h2>
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4 text-xs tabular-nums">
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Tổng ADS quan sát</div>
              <div className="text-lg font-semibold">{fanpageResult.total_observed_ads}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Active / Stopped</div>
              <div className="text-lg font-semibold">
                {fanpageResult.active_ads} / {fanpageResult.stopped_ads}
              </div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Mới 5 ngày</div>
              <div className="text-lg font-semibold">{fanpageResult.new_ads_5d}</div>
            </div>
            <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
              <div className="text-zinc-500">Domain xác minh</div>
              <div className="truncate text-sm font-semibold">
                {fanpageResult.verified_domains.join(", ") || "Không có"}
              </div>
            </div>
          </div>
          <div className="text-[11px] text-zinc-500">{fanpageResult.disclaimer}</div>
        </section>
      )}
    </div>
  );
}

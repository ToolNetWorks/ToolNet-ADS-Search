"use client";

import React, { useEffect, useState } from "react";
import Link from "next/link";
import { Layers, Loader2, Package, Search } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import type { WinningProductItem } from "@/types/api";

export default function WinningProductsPage() {
  const { authenticated } = useAuth();
  const [keyword, setKeyword] = useState("");
  const [items, setItems] = useState<WinningProductItem[]>([]);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadWinning = async (kw?: string) => {
    if (!authenticated) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await customerApi.discoverWinningProducts({
        keyword: kw?.trim() || null,
        page_size: 20,
      });
      setItems(res.items);
      setNote(res.coverage_reason);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError
          ? `${err.code}: ${err.message}`
          : "Không thể tải danh sách sản phẩm WIN.",
      );
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    if (authenticated) void loadWinning();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5">
        <h1 className="text-lg font-semibold text-zinc-950">Khám phá Sản phẩm WIN</h1>
        <p className="mt-1 text-xs text-zinc-500">
          Nhóm theo evidence sản phẩm đã xác minh trong phạm vi trang Local Search được phép. Tín hiệu WIN không khẳng định chắc chắn có lãi hay doanh số thực tế.
        </p>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void loadWinning(keyword);
          }}
          className="mt-4 flex flex-col gap-2 sm:flex-row"
        >
          <div className="relative flex-1">
            <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400" />
            <input
              type="text"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              placeholder="Lọc nhóm sản phẩm WIN theo tên/từ khóa..."
              className="w-full rounded-lg border border-zinc-300 py-2 pl-9 pr-3 text-sm focus:border-zinc-900 focus:outline-none"
            />
          </div>
          <button
            type="submit"
            disabled={busy || !authenticated}
            className="rounded-lg bg-zinc-950 px-5 py-2 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
          >
            {busy ? "Đang phân tích..." : "Khám phá WIN"}
          </button>
        </form>
      </div>

      {note && <div className="text-xs text-zinc-500">{note}</div>}
      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {busy ? (
        <div className="flex h-48 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải dữ liệu...
        </div>
      ) : items.length > 0 ? (
        <div className="grid gap-4 md:grid-cols-2">
          {items.map((item) => (
            <article key={item.product_group_id} className="rounded-xl border border-zinc-200 bg-white p-5 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <h2 className="text-sm font-semibold text-zinc-950">
                    {item.product_name ?? "Sản phẩm chưa đặt tên"}
                  </h2>
                  <span className="text-[11px] font-mono text-zinc-500">
                    Coverage: {item.data_coverage}
                  </span>
                </div>
                <Link
                  href={`/campaigns?productKey=${encodeURIComponent(item.product_group_id)}`}
                  className="inline-flex items-center gap-1 rounded-md bg-zinc-950 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
                >
                  <Layers className="h-3.5 w-3.5" /> Tạo Campaign
                </Link>
              </div>

              <div className="grid grid-cols-3 gap-2 rounded-lg border border-zinc-200 bg-zinc-50 p-3 text-xs tabular-nums">
                <div>
                  <div className="text-[11px] text-zinc-500">ADS quan sát</div>
                  <div className="font-semibold">{item.observed_ads} ({item.active_ads} active)</div>
                </div>
                <div>
                  <div className="text-[11px] text-zinc-500">Fanpage / Domain</div>
                  <div className="font-semibold">{item.distinct_fanpages} / {item.related_verified_domains}</div>
                </div>
                <div>
                  <div className="text-[11px] text-zinc-500">Burst / Scale</div>
                  <div className="font-semibold">
                    {item.burst_index?.toFixed(1) ?? "N/A"} / {item.scaling_score?.toFixed(1) ?? "N/A"}
                  </div>
                </div>
              </div>

              {item.ranking_reasons.length > 0 && (
                <div className="flex flex-wrap gap-1.5">
                  {item.ranking_reasons.map((r) => (
                    <span key={r.code} className="rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 text-[11px] text-zinc-700">
                      {r.detail}
                    </span>
                  ))}
                </div>
              )}

              <div className="text-[11px] text-zinc-500">{item.disclaimer}</div>
            </article>
          ))}
        </div>
      ) : (
        <div className="rounded-xl border border-zinc-200 bg-white p-10 text-center text-xs text-zinc-500">
          <Package className="mx-auto mb-2 h-8 w-8 text-zinc-300" />
          Chưa có nhóm sản phẩm WIN nào đạt evidence xác minh trong phạm vi trang hiện tại.
        </div>
      )}
    </div>
  );
}

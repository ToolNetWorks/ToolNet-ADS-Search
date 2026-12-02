"use client";

import React, { useEffect, useState } from "react";
import { History, Loader2, RotateCcw, Trash2 } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { formatShortDate } from "@/lib/format";
import { AdCard } from "@/components/ads/AdCard";
import type { LocalSearchAd, SearchHistoryItem } from "@/types/api";

export default function HistoryPage() {
  const { authenticated } = useAuth();
  const [items, setItems] = useState<SearchHistoryItem[]>([]);
  const [rerunResults, setRerunResults] = useState<LocalSearchAd[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadHistory = async () => {
    if (!authenticated) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const page = await customerApi.listHistory();
      setItems(page.items);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể tải lịch sử.",
      );
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void loadHistory();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  const handleRerun = async (historyId: string) => {
    setBusy(true);
    setErrorMsg(null);
    try {
      const res = await customerApi.rerunHistory(historyId);
      const rerunItems =
        res.local_search?.items ??
        (res.response && "items" in res.response
          ? res.response.items
          : res.response?.data?.items) ??
        [];
      setRerunResults(rerunItems);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Lỗi thực hiện lại.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-200 bg-white p-5">
        <div>
          <h1 className="text-lg font-semibold text-zinc-950">Lịch sử tìm kiếm (TASK 14)</h1>
          <p className="text-xs text-zinc-500">
            Mở lịch sử không tự gọi API upstream; thực hiện lại truy vấn chạy trên kho Local-first không tiêu tốn AI request.
          </p>
        </div>
        {items.length > 0 && (
          <button
            type="button"
            onClick={() => void customerApi.clearHistory().then(loadHistory)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
          >
            <Trash2 className="h-3.5 w-3.5" /> Xóa toàn bộ lịch sử
          </button>
        )}
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {busy ? (
        <div className="flex h-40 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải...
        </div>
      ) : items.length > 0 ? (
        <div className="overflow-hidden rounded-xl border border-zinc-200 bg-white">
          <table className="w-full text-left text-xs">
            <thead>
              <tr className="border-b border-zinc-200 bg-zinc-50 text-zinc-500">
                <th className="px-4 py-3 font-medium">Loại</th>
                <th className="px-4 py-3 font-medium">Truy vấn</th>
                <th className="px-4 py-3 font-medium">Nền tảng</th>
                <th className="px-4 py-3 font-medium">Kết quả</th>
                <th className="px-4 py-3 font-medium">Thời gian</th>
                <th className="px-4 py-3 font-medium text-right">Thao tác</th>
              </tr>
            </thead>
            <tbody>
              {items.map((h) => (
                <tr key={h.history_id} className="border-b border-zinc-100 last:border-0">
                  <td className="px-4 py-3 font-mono uppercase">{h.search_type}</td>
                  <td className="px-4 py-3 font-medium text-zinc-900">
                    {h.keyword ?? "(Tìm kiếm không từ khóa / media)"}
                  </td>
                  <td className="px-4 py-3 text-zinc-600">
                    {h.publisher_platforms.length ? h.publisher_platforms.join(", ") : "All platforms"}
                  </td>
                  <td className="px-4 py-3 tabular-nums">{h.returned_count}</td>
                  <td className="px-4 py-3 tabular-nums text-zinc-500">
                    {formatShortDate(h.searched_at)}
                  </td>
                  <td className="px-4 py-3 text-right">
                    <div className="inline-flex gap-1.5">
                      <button
                        type="button"
                        onClick={() => void handleRerun(h.history_id)}
                        className="inline-flex items-center gap-1 rounded border border-zinc-300 bg-white px-2.5 py-1 text-[11px] font-medium hover:bg-zinc-50"
                      >
                        <RotateCcw className="h-3 w-3" /> Chạy lại
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          void customerApi.deleteHistory(h.history_id).then(loadHistory)
                        }
                        className="rounded border border-zinc-200 p-1 text-zinc-500 hover:text-zinc-950"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="rounded-xl border border-zinc-200 bg-white p-10 text-center text-xs text-zinc-500">
          <History className="mx-auto mb-2 h-8 w-8 text-zinc-300" />
          Chưa có lịch sử tìm kiếm nào được ghi nhận.
        </div>
      )}

      {rerunResults && (
        <section className="space-y-3">
          <h2 className="text-sm font-semibold text-zinc-950">
            Kết quả thực hiện lại trên kho Local-first ({rerunResults.length})
          </h2>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {rerunResults.map((ad) => (
              <AdCard key={`${ad.platform}:${ad.library_id}`} ad={ad} />
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

"use client";

import React, { useEffect, useState } from "react";
import { Bookmark, FolderPlus, Loader2, Trash2 } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { ApiClientError, customerApi } from "@/lib/api";
import { AdCard } from "@/components/ads/AdCard";
import type { FavoriteCollectionSummary, HydratedFavoriteItem } from "@/types/api";

export default function FavoritesPage() {
  const { authenticated } = useAuth();
  const [collections, setCollections] = useState<FavoriteCollectionSummary[]>([]);
  const [activeCollection, setActiveCollection] = useState<string | null>(null);
  const [items, setItems] = useState<HydratedFavoriteItem[]>([]);
  const [newCollectionName, setNewCollectionName] = useState("");
  const [noteEdits, setNoteEdits] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const loadData = async (collectionId: string | null = activeCollection) => {
    if (!authenticated) return;
    setBusy(true);
    setErrorMsg(null);
    try {
      const [colRes, favRes] = await Promise.all([
        customerApi.listCollections(),
        customerApi.listFavorites(collectionId ? { collection_id: collectionId } : {}),
      ]);
      setCollections(colRes.items);
      setItems(favRes.items);
      const notes: Record<string, string> = {};
      for (const item of favRes.items) {
        notes[item.favorite.favorite_id] = item.favorite.note ?? "";
      }
      setNoteEdits(notes);
    } catch (err) {
      setErrorMsg(
        err instanceof ApiClientError ? `${err.code}: ${err.message}` : "Không thể tải danh sách yêu thích.",
      );
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void loadData(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authenticated]);

  const handleCreateCollection = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newCollectionName.trim()) return;
    try {
      await customerApi.createCollection(newCollectionName.trim());
      setNewCollectionName("");
      await loadData(activeCollection);
    } catch (err) {
      setErrorMsg(err instanceof ApiClientError ? err.message : "Không thể tạo bộ sưu tập.");
    }
  };

  return (
    <div className="space-y-6">
      <div className="rounded-xl border border-zinc-200 bg-white p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-lg font-semibold text-zinc-950">Quảng cáo đã lưu & Bộ sưu tập (TASK 14)</h1>
            <p className="text-xs text-zinc-500">
              Tham chiếu theo identity (platform, library_id), hỗ trợ tải media DIRECT_CDN_DOWNLOAD / HTTP_302_REDIRECT và ẩn dữ liệu khi nguồn hết quyền.
            </p>
          </div>
          <form onSubmit={(e) => void handleCreateCollection(e)} className="flex gap-2">
            <input
              type="text"
              value={newCollectionName}
              onChange={(e) => setNewCollectionName(e.target.value)}
              placeholder="Tên bộ sưu tập mới..."
              className="rounded-lg border border-zinc-300 px-3 py-1.5 text-xs"
            />
            <button
              type="submit"
              disabled={!authenticated}
              className="inline-flex items-center gap-1 rounded-lg bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
            >
              <FolderPlus className="h-3.5 w-3.5" /> Tạo bộ sưu tập
            </button>
          </form>
        </div>

        <div className="flex flex-wrap gap-1.5">
          <button
            type="button"
            onClick={() => {
              setActiveCollection(null);
              void loadData(null);
            }}
            className={`rounded-md border px-3 py-1 text-xs font-medium ${
              activeCollection === null
                ? "border-zinc-950 bg-zinc-950 text-white"
                : "border-zinc-200 bg-white text-zinc-700"
            }`}
          >
            Tất cả đã lưu
          </button>
          {collections.map((c) => (
            <button
              key={c.collection_id}
              type="button"
              onClick={() => {
                setActiveCollection(c.collection_id);
                void loadData(c.collection_id);
              }}
              className={`rounded-md border px-3 py-1 text-xs font-medium ${
                activeCollection === c.collection_id
                  ? "border-zinc-950 bg-zinc-950 text-white"
                  : "border-zinc-200 bg-white text-zinc-700"
              }`}
            >
              {c.name}
            </button>
          ))}
        </div>
      </div>

      {errorMsg && (
        <div className="rounded-lg border border-zinc-300 bg-zinc-100 p-3 text-xs font-medium text-zinc-900">
          {errorMsg}
        </div>
      )}

      {busy ? (
        <div className="flex h-48 items-center justify-center text-xs text-zinc-500">
          <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải quảng cáo đã lưu...
        </div>
      ) : items.length > 0 ? (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {items.map((item) => (
            <div key={item.favorite.favorite_id} className="flex flex-col gap-2">
              {item.ad && !item.source_unavailable ? (
                <AdCard ad={item.ad} downloadSurface="favorites" />
              ) : (
                <div className="rounded-xl border border-zinc-200 bg-white p-5 text-xs text-zinc-500">
                  Dữ liệu nguồn cho ID <span className="font-mono">{item.favorite.library_id}</span> đã hết quyền hoặc bị thu hồi ({item.source_unavailable_reason ?? "revoked"}).
                </div>
              )}

              <div className="flex items-center gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2">
                <input
                  type="text"
                  value={noteEdits[item.favorite.favorite_id] ?? ""}
                  onChange={(e) =>
                    setNoteEdits((prev) => ({
                      ...prev,
                      [item.favorite.favorite_id]: e.target.value,
                    }))
                  }
                  placeholder="Ghi chú cá nhân..."
                  className="flex-1 text-xs text-zinc-800 focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() =>
                    void customerApi.updateFavoriteNote(
                      item.favorite.favorite_id,
                      noteEdits[item.favorite.favorite_id] || null,
                    )
                  }
                  className="rounded border border-zinc-300 px-2 py-1 text-[11px] font-medium hover:bg-zinc-50"
                >
                  Lưu ghi chú
                </button>
                <button
                  type="button"
                  onClick={() =>
                    void customerApi
                      .removeFavorite(item.favorite.favorite_id)
                      .then(() => loadData(activeCollection))
                  }
                  title="Bỏ lưu"
                  className="rounded border border-zinc-200 p-1 text-zinc-500 hover:text-zinc-950"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : (
        <div className="rounded-xl border border-zinc-200 bg-white p-10 text-center text-xs text-zinc-500">
          <Bookmark className="mx-auto mb-2 h-8 w-8 text-zinc-300" />
          Chưa có quảng cáo nào trong danh sách yêu thích.
        </div>
      )}
    </div>
  );
}

"use client";

import React, { Suspense, lazy } from "react";
import { X } from "lucide-react";
import { usePathname, useSearchParams } from "next/navigation";
import Link from "next/link";

const AdDetailView = lazy(() =>
  import("@/components/ads/AdDetailView").then((mod) => ({ default: mod.AdDetailView }))
);

export default function AdDetailModalPage() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  // Used for potential future enhancements
  void pathname.split("/").pop();
  void searchParams.get("platform");

  return (
    <div className="fixed inset-0 z-50 flex flex-col bg-white">
      {/* Modal Header */}
      <div className="sticky top-0 z-10 flex items-center justify-between gap-3 border-b border-zinc-200 bg-white/95 backdrop-blur-sm px-4 py-3">
        <div className="flex items-center gap-2 text-xs text-zinc-500">
          <Link
            href="/"
            className="inline-flex items-center gap-1 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 font-medium text-zinc-800 hover:bg-zinc-50"
          >
            Tìm kiếm quảng cáo
          </Link>
          <span>/</span>
          <span className="font-semibold text-zinc-950">Chi tiết quảng cáo</span>
        </div>
        <button
          type="button"
          onClick={() => window.history.back()}
          className="inline-flex shrink-0 items-center justify-center rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900"
          aria-label="Đóng modal"
        >
          <X className="h-5 w-5" />
        </button>
      </div>

      {/* Modal Content */}
      <div className="flex-1 overflow-y-auto p-4 lg:p-6">
        <Suspense fallback={<div className="p-8 text-xs text-zinc-500">Đang tải...</div>}>
          <AdDetailView />
        </Suspense>
      </div>
    </div>
  );
}
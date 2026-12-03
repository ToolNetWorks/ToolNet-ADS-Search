"use client";

import React, { Suspense, lazy } from "react";

const AdDetailView = lazy(() =>
  import("@/components/ads/AdDetailView").then((mod) => ({ default: mod.AdDetailView }))
);

export default function AdDetailPage() {
  return (
    <Suspense fallback={<div className="p-8 text-xs text-zinc-500">Đang tải...</div>}>
      <AdDetailView />
    </Suspense>
  );
}
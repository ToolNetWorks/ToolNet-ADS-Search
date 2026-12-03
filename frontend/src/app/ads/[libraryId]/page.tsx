"use client";

import React, { Suspense, lazy } from "react";

const AdDetailContent = lazy(() =>
  import("./AdDetailContent").then((mod) => ({ default: mod.AdDetailContent }))
);

export default function AdDetailPage() {
  return (
    <Suspense fallback={<div className="p-8 text-xs text-zinc-500">Đang tải...</div>}>
      <AdDetailContent />
    </Suspense>
  );
}
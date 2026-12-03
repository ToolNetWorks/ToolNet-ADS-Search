"use client";

import { Loader2 } from "lucide-react";

export function AdDetailLoadingState() {
  return (
    <div className="flex h-64 items-center justify-center text-sm text-zinc-500">
      <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Đang tải ADS Detail...
    </div>
  );
}
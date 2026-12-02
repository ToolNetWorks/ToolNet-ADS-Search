"use client";

import React, { Suspense } from "react";
import { PlannerWorkspace } from "@/components/campaigns/PlannerWorkspace";

export default function CampaignsPage() {
  return (
    <Suspense
      fallback={
        <div className="p-6 text-xs text-[#667085]">Đang tải Campaign Budget Planner V2...</div>
      }
    >
      <PlannerWorkspace />
    </Suspense>
  );
}

import { formatNumeric } from "@/lib/format";
import type { LocalSearchAd } from "@/types/api";
import { AdDetailEstimateOverview } from "./AdDetailEstimateOverview";

export function AdDetailKpiBentoTiles({ ad }: { ad: LocalSearchAd }) {
  const a = ad.analytics;
  const scores = [
    ["Scaling Score", ad.scaling_score, "Chưa đủ lịch sử quan sát"],
    ["Burst Index", ad.burst_index, "Chưa đủ lịch sử quan sát"],
    ["Điểm sản phẩm tiềm năng", a.winning_product_score?.value],
    ["Điểm chất lượng dữ liệu", a.data_quality_score?.value],
    ["Mẫu quảng cáo trùng", a.duplicate_statistics.duplicate_count],
  ] as const;
  return (
    <>
      <AdDetailEstimateOverview ad={ad} />
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
        {scores.map(([label, value, reason]) => (
          <div className="rounded-lg bg-zinc-50 p-2" key={label}>
            <div className="text-xs text-zinc-500">{label}</div>
            <strong className="text-xs">
              {value == null ? reason ?? "Đang tích lũy dữ liệu" : formatNumeric(value)}
            </strong>
          </div>
        ))}
      </div>
    </>
  );
}

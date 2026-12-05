import { formatNumeric } from "@/lib/format";
import type { LocalSearchAd } from "@/types/api";
import { AdDetailEstimateOverview } from "./AdDetailEstimateOverview";

export function AdDetailKpiBentoTiles({ ad, compact = false }: { ad: LocalSearchAd; compact?: boolean }) {
  const duplicates = ad.analytics.duplicate_statistics;
  const signals = [
    ["Số ngày chạy", ad.running_days ?? ad.predictive?.running_days],
    ["Bản trùng đã xác minh", ad.duplicate_count ?? (duplicates.status === "AVAILABLE" ? duplicates.duplicate_count : null)],
    ["Burst Index", ad.burst_index],
    ["Scaling Score", ad.scaling_score],
  ] as const;
  const known = signals.filter(([, value]) => value != null);
  return <>
    <AdDetailEstimateOverview ad={ad} compact={compact} />
    {known.length > 0 && <dl className="flex flex-wrap gap-x-4 gap-y-2 border-t border-slate-100 pt-2.5 text-xs">
      {known.map(([label, value]) => <div key={label} className="flex items-baseline gap-x-1.5">
        <dt className="text-slate-600">{label}</dt><dd className="font-semibold tabular-nums text-slate-900">{formatNumeric(value)}</dd>
      </div>)}
    </dl>}
  </>;
}

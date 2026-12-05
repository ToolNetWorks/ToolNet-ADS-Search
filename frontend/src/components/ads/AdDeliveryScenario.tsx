"use client";

import { useRef, useState } from "react";
import { Info, UsersRound, Wallet } from "lucide-react";
import { Modal } from "@/components/ui/Modal";
import type { PredictivePerformance } from "@/types/api";

type Amount = string | number | null;
const numberFormat = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 20 });

function displayAmount(value: NonNullable<Amount>) {
  // Intl preserves decimal-string precision without shortening large amounts.
  return numberFormat.format(value as number | `${number}`);
}

function PerformanceMetric({ spend, base, low, high, unit, compact }: {
  spend?: boolean; base: Amount; low: Amount; high: Amount; unit: string | null; compact: boolean;
}) {
  if (base == null && low == null && high == null) return null;
  const Icon = spend ? Wallet : UsersRound;
  const hasRange = low != null && high != null;
  const span = hasRange ? Number(high) - Number(low) : null;
  const marker = span != null && span >= 0 && base != null
    ? span === 0 ? 50 : Math.max(0, Math.min(100, (Number(base) - Number(low)) / span * 100))
    : null;

  return <div className={`@container row-span-4 grid min-w-0 grid-rows-subgrid gap-y-0 rounded-xl border border-slate-200/80 ${compact ? "p-2.5" : "p-3 sm:p-5"} ${spend ? "bg-indigo-50/50" : "bg-teal-50/50"}`}>
    <dt className="flex items-center gap-1.5 text-xs font-medium text-slate-700">
      <Icon aria-hidden="true" className={`hidden size-3.5 shrink-0 @[9rem]:block ${spend ? "text-indigo-600" : "text-teal-700"}`} />
      {spend ? "Chi tiêu mô phỏng" : "Tiếp cận mô phỏng"}
    </dt>
    <dd className="mt-2 flex flex-wrap items-baseline gap-x-1.5 tabular-nums">
      <strong className={`min-w-0 break-words font-semibold leading-none tracking-tight text-slate-950 ${compact ? "text-[clamp(1.125rem,15cqw,1.6rem)]" : "text-[clamp(1.35rem,13cqw,2.4rem)]"}`}>
        {base == null ? "—" : displayAmount(base)}
      </strong>
      {unit && <span className="text-[11px] font-medium text-slate-600 sm:text-xs">{unit}</span>}
    </dd>
    {hasRange && <dd aria-hidden="true" className={`relative mx-1 mt-3 h-1 rounded-full ${spend ? "bg-indigo-200" : "bg-teal-200"}`}>
      {marker != null && <span className={`absolute top-1/2 size-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white shadow-sm ${spend ? "bg-indigo-600" : "bg-teal-700"}`} style={{ left: marker + "%" }} />}
    </dd>}
    {(low != null || high != null) && <dd className="mt-2 break-words text-[11px] leading-snug sm:text-xs tabular-nums text-slate-600">
      <span className="sr-only">Khoảng </span>
      {hasRange ? `${displayAmount(low)} – ${displayAmount(high)}` : low != null ? `Từ ${displayAmount(low)}` : `Tối đa ${displayAmount(high!)}`}
    </dd>}
  </div>;
}

function MethodInfo({ result }: { result: PredictivePerformance }) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  return <>
    <button ref={trigger} type="button" aria-label="Thông tin về ước tính hiệu suất" aria-haspopup="dialog"
      onClick={() => setOpen(true)} className="inline-flex size-10 items-center justify-center rounded-full text-slate-500 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-indigo-600">
      <Info aria-hidden="true" className="size-4" />
    </button>
    <Modal open={open} onOpenChange={(next) => { setOpen(next); if (!next) trigger.current?.focus(); }}
      title="Cách ước tính hiệu suất" description="Mô phỏng phân phối · Độ tin cậy thấp">
      <div className="max-h-[55dvh] space-y-4 overflow-y-auto pr-2 text-sm leading-relaxed text-slate-700">
        <section><h3 className="font-semibold text-slate-950">Phương pháp và giả định</h3>
          <ul className="mt-2 list-disc space-y-1.5 pl-5">{result.assumptions.map(note => <li key={note}>{note}</li>)}</ul>
        </section>
        {Object.keys(result.benchmark_source).length > 0 && <section><h3 className="font-semibold text-slate-950">Nguồn tham chiếu</h3>
          <dl className="mt-2 space-y-2">{Object.entries(result.benchmark_source).map(([name, source]) =>
            <div key={name}><dt className="font-medium">{name === "cpm" ? "CPM" : "Tần suất"}</dt><dd className="break-words">{source}</dd></div>)}</dl>
        </section>}
      </div>
    </Modal>
  </>;
}

export function AdDeliveryScenario({ result, compact = false }: { result: PredictivePerformance; compact?: boolean }) {
  if (result.mode !== "SCENARIO") return null;
  if ([result.estimated_spend_base, result.estimated_spend_min, result.estimated_spend_max,
    result.estimated_reach_base, result.estimated_reach_min, result.estimated_reach_max].every(v => v == null)) return null;

  return <section aria-label="Ước tính hiệu suất" className="col-span-full min-w-0">
    <div className="mb-2 flex items-center justify-between">
      <h3 className={`font-semibold tracking-tight text-slate-950 ${compact ? "text-sm" : "text-xl"}`}>Ước tính hiệu suất</h3>
      {!compact && <MethodInfo result={result} />}
    </div>
    <dl className={`grid grid-cols-[repeat(auto-fit,minmax(min(100%,7.5rem),1fr))] ${compact ? "gap-2" : "gap-3"}`}>
      <PerformanceMetric spend base={result.estimated_spend_base} low={result.estimated_spend_min} high={result.estimated_spend_max} unit={result.currency} compact={compact} />
      <PerformanceMetric base={result.estimated_reach_base} low={result.estimated_reach_min} high={result.estimated_reach_max} unit="người" compact={compact} />
    </dl>
    <p className="mt-2 text-[11px] leading-snug text-slate-500">Số mô phỏng có thể khác kết quả thực tế.</p>
  </section>;
}

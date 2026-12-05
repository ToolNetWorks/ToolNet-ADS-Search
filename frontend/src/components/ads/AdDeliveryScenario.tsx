"use client";

import { useState } from "react";
import type { FormEvent } from "react";
import { customerApi } from "@/lib/api";
import { formatNumeric } from "@/lib/format";
import type { DeliveryAssumptions, LocalSearchAd, PredictivePerformance, ScenarioValues } from "@/types/api";

const levels = [["low", "Min"], ["base", "Cơ sở"], ["high", "Max"]] as const;
const inputs = [["daily_impressions", "Lượt hiển thị/ngày"], ["cpm", "CPM"], ["frequency", "Tần suất cả kỳ"]] as const;

export function AdDeliveryScenario({ ad, initial, compact = false }: {
  ad: LocalSearchAd; initial: PredictivePerformance; compact?: boolean;
}) {
  const [custom, setCustom] = useState<PredictivePerformance | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const result = custom ?? initial;
  const parameters = result.parameters;
  const runningDays = result.running_days ?? ad.running_days;

  async function recalculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    function range(key: keyof Omit<DeliveryAssumptions, "currency">): ScenarioValues {
      return { low: String(form.get(key + "-low")), base: String(form.get(key + "-base")), high: String(form.get(key + "-high")) };
    }
    setBusy(true);
    setError("");
    try {
      const updated = await customerApi.calculateDeliveryScenario(ad.library_id, ad.platform, {
        currency: String(form.get("currency")).toUpperCase(), daily_impressions: range("daily_impressions"),
        cpm: range("cpm"), frequency: range("frequency"),
      });
      if (updated.mode === "INSUFFICIENT_DATA") {
        setError(updated.assumptions.join(" "));
        return;
      }
      setCustom(updated);
    } catch {
      setError("Chưa tính được kịch bản. Kiểm tra Min ≤ Cơ sở ≤ Max, CPM dương và tần suất từ 1.");
    } finally {
      setBusy(false);
    }
  }

  if (result.mode !== "SCENARIO" || !parameters) {
    return <p className="col-span-full text-xs text-zinc-600">Chưa đủ dữ liệu cho kịch bản. {result.assumptions[0]}</p>;
  }
  const rows = [
    [`Chi tiêu (${result.currency})`, result.estimated_spend_min, result.estimated_spend_base, result.estimated_spend_max],
    ["Tiếp cận (người)", result.estimated_reach_min, result.estimated_reach_base, result.estimated_reach_max],
  ] as const;
  return <section aria-label="Kịch bản phân phối" className="col-span-full min-w-0 space-y-2 rounded-lg border border-zinc-200 bg-white p-3 text-xs">
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <strong>Kịch bản giả định</strong><span className="text-zinc-600">Tin cậy thấp · chưa hiệu chỉnh</span>
    </div>
    <table className="w-full text-right tabular-nums">
      <thead><tr><th scope="col" className="text-left font-normal">Chỉ số</th>{levels.map(([key, label]) => <th key={key} scope="col">{label}</th>)}</tr></thead>
      <tbody>{rows.map(([label, ...values]) => <tr key={label}>
        <th scope="row" className="text-left font-medium">{label}</th>
        {values.map((n, i) => <td key={i} className={i === 1 ? "font-semibold" : undefined}>{formatNumeric(n)}</td>)}
      </tr>)}</tbody>
    </table>
    {!compact && <p className="text-zinc-600">{ad.country_code ?? "Chưa rõ thị trường"} · {ad.category ?? "Chưa rõ ngành"} · {runningDays == null ? "Chưa rõ ngày chạy" : `${formatNumeric(runningDays)} ngày chạy`} · {ad.duplicate_count == null ? "Chưa rõ số bản sao" : `${formatNumeric(ad.duplicate_count)} bản sao`}{result.observed_group_size != null && ` · Nhóm gồm ${formatNumeric(result.observed_group_size)} quảng cáo`} · {ad.ad_variant_count != null || ad.creative_variants != null ? `${formatNumeric(ad.ad_variant_count ?? ad.creative_variants?.length)} biến thể` : "Chưa rõ số biến thể"}</p>}
      <details><summary className="cursor-pointer font-semibold">Phương pháp, nguồn và giả định</summary>
        <ul className="my-2 list-disc space-y-1 pl-5">{result.assumptions.map(note => <li key={note}>{note}</li>)}</ul>
        {Object.entries(result.benchmark_source).map(([name, source]) => <p className="break-words" key={name}>{name === "cpm" ? "CPM" : "Tần suất"} · {source}</p>)}
        <p className="mt-1 text-zinc-600">Phương pháp {result.estimation_method} · Tính lúc {new Date(result.calculated_at).toLocaleString("vi-VN")}</p>
      </details>
      {!compact && <details><summary className="cursor-pointer font-semibold">Điều chỉnh kịch bản</summary>
        <form key={result.calculated_at} onSubmit={recalculate} className="mt-2 space-y-2">
          <label>Tiền tệ cho CPM <input className="w-20 rounded border p-1" name="currency" required pattern="[A-Za-z]{3}" maxLength={3} defaultValue={parameters.currency}/></label>
          <div className="grid grid-cols-3 gap-2">{inputs.map(([key, label]) => <fieldset key={key} className="col-span-3 grid grid-cols-3 gap-2"><legend className="font-medium">{label}</legend>
            {levels.map(([level, text]) => <label key={level}>{text}<input className="block w-full rounded border p-1 text-base" name={key + "-" + level} aria-label={label + " " + text} type="number" required step="any" min={key === "frequency" ? 1 : key === "cpm" ? 0.000001 : 0} defaultValue={parameters[key][level]}/></label>)}
          </fieldset>)}</div>
          <button type="submit" disabled={busy} className="rounded bg-blue-700 px-3 py-2 font-semibold text-white">{busy ? "Đang tính…" : "Tính kịch bản"}</button>
          {custom && <button type="button" className="ml-2 underline" disabled={busy} onClick={() => { setCustom(null); setError(""); }}>Khôi phục mặc định</button>}
          {error && <p role="alert">{error}</p>}
        </form>
      </details>}
  </section>;
}

"use client";
import { useState, type FormEvent } from "react";
import { customerApi } from "@/lib/api";
import type { AdAnalytics, LocalSearchAd } from "@/types/api";
import { AnalyticsTable } from "./AdDetailEstimateDetailPanel";

export function AdDetailSimulation({ ad }: { ad: LocalSearchAd }) {
  const [result, setResult] = useState<AdAnalytics | null>(null),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (busy) return;
    const form = new FormData(e.currentTarget);
    const inputs = Object.fromEntries(
      Array.from(form.entries()).filter(([, value]) => value !== ""),
    );
    setBusy(true);
    setError("");
    setResult(null);
    try {
      setResult(
        await customerApi.simulateAd(ad.library_id, ad.platform, inputs),
      );
    } catch {
      setError(
        "Chưa thể tính mô phỏng. Vui lòng kiểm tra ngân sách và các giả định.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <details className="mt-3 rounded-lg border border-blue-100 p-3">
      <summary className="cursor-pointer text-sm font-semibold">
        Mô phỏng ngân sách chiến dịch
      </summary>
      <form onSubmit={submit} className="mt-3 space-y-3">
        <p className="text-xs text-zinc-600">
          Nhập ngân sách cho một chiến dịch. Thông số để trống sẽ dùng mốc tham
          chiếu phù hợp nếu có. Các bản sao mẫu quảng cáo dùng chung ngân sách.
        </p>
        <div className="grid grid-cols-2 gap-2">
          {(
            [
              ["daily_budget", "Ngân sách mỗi ngày"],
              ["running_days", "Số ngày chạy"],
              ["cpm", "CPM giả định"],
              ["frequency", "Tần suất giả định"],
              ["ctr_percent", "Tỷ lệ nhấp (%)"],
              ["cvr_percent", "Hội thoại trên lượt nhấp (%)"],
            ] as const
          ).map(([name, label]) => (
            <label key={name} className="text-xs">
              {label}
              <input
                className="mt-1 w-full rounded border p-2"
                name={name}
                type="number"
                min={
                  name === "frequency" || name === "running_days" ? 1 : 0.000001
                }
                max={
                  name.endsWith("percent")
                    ? 100
                    : name === "running_days"
                      ? 3650
                      : undefined
                }
                step={name === "running_days" ? 1 : "any"}
                defaultValue={
                  name === "running_days" ? ad.running_days || 1 : undefined
                }
                required={name === "daily_budget" || name === "running_days"}
              />
            </label>
          ))}
          <label className="text-xs">
            Đơn vị tiền
            <select
              name="currency"
              className="mt-1 w-full rounded border p-2"
              defaultValue={ad.analytics.comparison_context?.currency || "VND"}
            >
              {["VND", "USD", "EUR", "GBP", "PLN"].map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
          </label>
        </div>
        <details className="rounded border p-2 text-xs">
          <summary className="cursor-pointer">
            Khoảng giả định thấp và cao
          </summary>
          <p className="my-2">
            Nhập hai cận nếu thông số có thể thay đổi. Khi chỉ có hai cận, giá
            trị cơ sở là trung điểm.
          </p>
          {(
            [
              ["cpm", "CPM"],
              ["frequency", "Tần suất"],
              ["ctr_percent", "Tỷ lệ nhấp (%)"],
              ["cvr_percent", "Hội thoại trên lượt nhấp (%)"],
            ] as const
          ).map(([name, label]) => (
            <fieldset className="mb-2 grid grid-cols-2 gap-2" key={name}>
              <legend>{label}</legend>
              {(
                [
                  ["low", "Thấp"],
                  ["high", "Cao"],
                ] as const
              ).map(([bound, text]) => (
                <label key={bound}>
                  {text}
                  <input
                    className="w-full rounded border p-2"
                    type="number"
                    step="any"
                    min={name === "frequency" ? 1 : 0.000001}
                    max={name.endsWith("percent") ? 100 : undefined}
                    name={name + "_" + bound}
                  />
                </label>
              ))}
            </fieldset>
          ))}
        </details>
        <button
          disabled={busy}
          className="rounded bg-blue-700 px-3 py-2 text-sm text-white"
        >
          {busy ? "Đang tính…" : "Tính mô phỏng"}
        </button>
        {error && <p role="alert">{error}</p>}
      </form>
      {result && (
        <section aria-label="Kết quả mô phỏng" className="mt-4">
          <h3 className="font-semibold">Kết quả mô phỏng</h3>
          <p className="mb-2 text-xs">
            Khoảng thấp – cơ sở – cao phản ánh giả định đầu vào. Ngân sách dự
            kiến là tổng ngân sách cho kỳ mô phỏng.
          </p>
          <AnalyticsTable analytics={result} />
        </section>
      )}
    </details>
  );
}

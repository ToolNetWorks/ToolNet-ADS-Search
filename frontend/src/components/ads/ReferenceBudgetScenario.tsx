import { formatAnalyticsMetric, formatNumeric, formatShortDate, safeExternalHref } from "@/lib/format";
import type { AdAnalytics } from "@/types/api";

export function ReferenceBudgetScenario({ analytics, expanded = false }: { analytics: AdAnalytics; expanded?: boolean }) {
  const scenario = analytics.budget_scenario;
  if (!scenario) return null;
  const source = safeExternalHref(scenario.daily_budget.evidence_references[0]);

  return (
    <section aria-label="Mô phỏng theo ngân sách tham khảo" className="my-2 space-y-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-zinc-800">
      <h4 className="font-semibold">Mô phỏng theo ngân sách tham khảo</h4>
      <p>Giả sử dành {formatAnalyticsMetric(scenario.daily_budget)}/ngày cho một quảng cáo trong {scenario.running_days} ngày.</p>
      <p>Chi tiêu mô phỏng · <strong>{formatAnalyticsMetric(scenario.spend)}</strong></p>
      {scenario.spend.scenarios && scenario.spend.lower_bound !== scenario.spend.upper_bound && (
        <p>Chi tiêu cơ sở · {formatNumeric(scenario.spend.scenarios.base)} {scenario.spend.currency}</p>
      )}
      <p>Tiếp cận mô phỏng · <strong>{formatAnalyticsMetric(scenario.reach)}</strong></p>
      {scenario.reach.scenarios && <p>Tiếp cận cơ sở · {formatNumeric(scenario.reach.scenarios.base)} người</p>}
      {expanded && <p>{scenario.methodology}{" "}
        {source && <a className="underline" href={source} rel="noreferrer" target="_blank">{new URL(source).hostname}</a>}
        {scenario.reference_updated_at && ` · Cập nhật ${formatShortDate(scenario.reference_updated_at)}`}
      </p>}
    </section>
  );
}

import type {
  AnalyticsMetric,
  MessageDestinationApp,
  MetaPlatformId,
} from "@/types/api";

export const ALL_META_PLATFORMS: ReadonlyArray<{
  id: MetaPlatformId;
  label: string;
  shortLabel: string;
}> = [
  { id: "facebook", label: "Facebook", shortLabel: "FB" },
  { id: "instagram", label: "Instagram", shortLabel: "IG" },
  { id: "whatsapp", label: "WhatsApp", shortLabel: "WA" },
  { id: "messenger", label: "Messenger", shortLabel: "MSG" },
  { id: "threads", label: "Threads", shortLabel: "THR" },
  { id: "audience_network", label: "Audience Network", shortLabel: "AN" },
];

export const MESSAGE_DESTINATION_LABELS: Record<MessageDestinationApp, string> = {
  whatsapp: "CTA → WhatsApp",
  messenger: "CTA → Messenger",
  instagram_direct: "CTA → Instagram Direct",
  other: "CTA → Tin nhắn khác",
};

export function safeExternalHref(rawUrl: string | null | undefined): string | null {
  if (!rawUrl) return null;
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === "https:" || parsed.protocol === "http:") {
      return parsed.toString();
    }
    return null;
  } catch {
    return null;
  }
}

export function formatShortDate(iso: string | null | undefined): string {
  if (!iso) return "Chưa rõ";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "Chưa rõ";
  return d.toLocaleDateString("vi-VN", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
  });
}

export function formatNumeric(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "Chưa có dữ liệu";
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return String(value);
  return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 }).format(num);
}

export function formatRangeDisplay(
  minVal: string | number | null | undefined,
  maxVal: string | number | null | undefined,
  suffix = "",
): string {
  if (
    (minVal === null || minVal === undefined || minVal === "") &&
    (maxVal === null || maxVal === undefined || maxVal === "")
  ) {
    return "Chưa có dữ liệu";
  }
  const low = formatNumeric(minVal);
  const high = formatNumeric(maxVal);
  if (minVal !== null && maxVal !== null && String(minVal) === String(maxVal)) {
    return `${low}${suffix ? ` ${suffix}` : ""}`;
  }
  return `${low} – ${high}${suffix ? ` ${suffix}` : ""}`;
}

export function formatAnalyticsMetric(metric: AnalyticsMetric | null | undefined): string {
  if (!metric || metric.status !== "AVAILABLE" || metric.value === null) {
    return "Chưa có dữ liệu";
  }
  const currency = metric.currency ? ` ${metric.currency}` : "";
  if (metric.lower_bound !== null && metric.upper_bound !== null && metric.lower_bound !== metric.upper_bound) {
    return `${formatNumeric(metric.lower_bound)} – ${formatNumeric(metric.upper_bound)}${currency}`;
  }
  return `${formatNumeric(metric.value)}${currency}`;
}

export function extractDomainLabel(url: string | null | undefined): string | null {
  const safe = safeExternalHref(url);
  if (!safe) return null;
  try {
    return new URL(safe).hostname;
  } catch {
    return null;
  }
}

const MISSING_REASON_LABELS: Record<string, string> = {
  missing_impressions_evidence: "Nguồn chưa cung cấp lượt hiển thị (impressions)",
  missing_country_scope: "Thiếu quốc gia để đối chiếu benchmark",
  missing_verified_cpm_benchmark: "Chưa có benchmark CPM đã xác minh",
  missing_verified_frequency_benchmark: "Chưa có benchmark Frequency đã xác minh",
  missing_verified_ctr_benchmark: "Chưa có benchmark CTR đã xác minh",
  missing_verified_conversation_rate_benchmark: "Chưa có benchmark tỷ lệ hội thoại đã xác minh",
  analytics_not_yet_computed: "Đang chờ tác vụ tính toán phân tích",
  analytics_missing_expired_or_incompatible: "Thiếu dữ liệu đầu vào hoặc benchmark phù hợp",
  insufficient_baseline_window_coverage: "Chưa đủ snapshot nền nhiều ngày",
  insufficient_current_window_coverage: "Chưa đủ snapshot chu kỳ hiện tại",
  missing_impressions_history: "Chưa có chuỗi lịch sử impressions theo ngày",
  insufficient_running_days: "Số ngày chạy chưa đạt ngưỡng đánh giá",
  missing_valid_burst_history: "Chưa đủ lịch sử nhiều ngày để tính Burst",
  missing_valid_scaling_history: "Chưa đủ lịch sử nhiều ngày để tính Scaling",
  missing_duplicate_evidence: "Chưa hoàn tất quét trùng lặp creative",
  missing_budget_target: "Chưa chọn mục tiêu ngân sách giả lập",
  stale_observations_exceeded: "Dữ liệu quan sát gần nhất đã quá hạn tươi mới",
  missing_start_date: "Thiếu ngày bắt đầu xác minh",
};

export function translateMissingReasons(
  reasonCodes: readonly string[] | null | undefined,
  fallback = "Chưa đủ dữ liệu",
): string {
  if (!reasonCodes || reasonCodes.length === 0) return fallback;
  const labels = reasonCodes
    .map((code) => MISSING_REASON_LABELS[code] ?? code.replace(/_/g, " "))
    .filter((item, idx, arr) => Boolean(item) && arr.indexOf(item) === idx);
  return labels.length > 0 ? labels.join("; ") : fallback;
}

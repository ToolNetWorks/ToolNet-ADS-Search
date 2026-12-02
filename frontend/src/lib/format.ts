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

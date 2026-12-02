import {
  AtSign,
  Camera,
  Globe,
  MessageCircle,
  MessageSquare,
  Share2,
} from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { MESSAGE_DESTINATION_LABELS } from "@/lib/format";
import type { MessageDestinationApp } from "@/types/api";

const PLATFORM_LABELS: Record<string, { label: string; color: string; Icon: LucideIcon }> = {
  facebook: { label: "Facebook", color: "#1877F2", Icon: Globe },
  instagram: { label: "Instagram", color: "#E4405F", Icon: Camera },
  whatsapp: { label: "WhatsApp", color: "#16A34A", Icon: MessageCircle },
  messenger: { label: "Messenger", color: "#0084FF", Icon: MessageSquare },
  threads: { label: "Threads", color: "#111827", Icon: AtSign },
  audience_network: { label: "Audience Network", color: "#0866FF", Icon: Share2 },
};

export function PlatformBadgeList({
  platforms,
  messagingDestinations = [],
  messageDestinationApp,
}: {
  platforms: string[];
  messagingDestinations?: MessageDestinationApp[];
  messageDestinationApp?: MessageDestinationApp | null;
}) {
  const destinations = Array.from(
    new Set([
      ...messagingDestinations,
      ...(messageDestinationApp ? [messageDestinationApp] : []),
    ]),
  );

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {!platforms.length && <span className="text-[11px] text-zinc-500">Nền tảng: Chưa có dữ liệu</span>}
      {!destinations.length && <span className="text-[11px] text-zinc-500">Ứng dụng nhắn tin: Chưa có dữ liệu</span>}
      {platforms.map((plat) => {
        const key = plat.toLowerCase();
        const entry = PLATFORM_LABELS[key] ?? { label: plat, color: "#667085", Icon: Share2 };
        const Icon = entry.Icon;
        return (
          <span
            key={key}
            title={`Hiển thị trên ${entry.label}`}
            className="inline-flex items-center gap-1 rounded border bg-white px-1.5 py-0.5 text-[11px] font-medium text-zinc-800"
            style={{ borderColor: `${entry.color}55`, backgroundColor: `${entry.color}12` }}
          >
            <Icon className="h-3 w-3" style={{ color: entry.color }} />
            <span>{entry.label}</span>
          </span>
        );
      })}
      {destinations.map((destination) => (
        <span
          key={destination}
          title="Ứng dụng nhận tin nhắn từ CTA (tách biệt với nền tảng hiển thị)"
          className="inline-flex items-center gap-1 rounded border border-violet-200 bg-violet-50 px-1.5 py-0.5 text-[11px] font-medium text-violet-800"
        >
          <MessageCircle className="h-3 w-3 text-violet-600" />
          <span>{MESSAGE_DESTINATION_LABELS[destination]}</span>
        </span>
      ))}
    </div>
  );
}

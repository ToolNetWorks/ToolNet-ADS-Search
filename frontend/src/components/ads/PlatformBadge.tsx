import React from "react";
import {
  AtSign,
  Camera,
  Globe,
  MessageCircle,
  MessageSquare,
  Share2,
} from "lucide-react";
import { MESSAGE_DESTINATION_LABELS } from "@/lib/format";
import type { MessageDestinationApp } from "@/types/api";

const PLATFORM_LABELS: Record<string, { label: string; Icon: React.ComponentType<{ className?: string }> }> = {
  facebook: { label: "Facebook", Icon: Globe },
  instagram: { label: "Instagram", Icon: Camera },
  whatsapp: { label: "WhatsApp", Icon: MessageCircle },
  messenger: { label: "Messenger", Icon: MessageSquare },
  threads: { label: "Threads", Icon: AtSign },
  audience_network: { label: "Audience Network", Icon: Share2 },
};

export function PlatformBadgeList({
  platforms,
  messageDestinationApp,
}: {
  platforms: string[];
  messageDestinationApp?: MessageDestinationApp | null;
}) {
  if (!platforms.length && !messageDestinationApp) {
    return (
      <span className="inline-flex items-center gap-1 rounded border border-zinc-200 bg-zinc-50 px-2 py-0.5 text-[11px] font-medium text-zinc-500">
        Unknown platform
      </span>
    );
  }

  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {platforms.map((plat) => {
        const key = plat.toLowerCase();
        const entry = PLATFORM_LABELS[key] ?? { label: plat, Icon: Share2 };
        const Icon = entry.Icon;
        return (
          <span
            key={key}
            title={`Hiển thị trên ${entry.label}`}
            className="inline-flex items-center gap-1 rounded border border-zinc-200 bg-zinc-50 px-1.5 py-0.5 text-[11px] font-medium text-zinc-800"
          >
            <Icon className="h-3 w-3 text-zinc-600" />
            <span>{entry.label}</span>
          </span>
        );
      })}
      {messageDestinationApp && (
        <span
          title="Ứng dụng nhận tin nhắn từ CTA (tách biệt với nền tảng hiển thị)"
          className="inline-flex items-center gap-1 rounded border border-zinc-900 bg-zinc-900 px-1.5 py-0.5 text-[11px] font-medium text-white"
        >
          <MessageCircle className="h-3 w-3" />
          <span>{MESSAGE_DESTINATION_LABELS[messageDestinationApp]}</span>
        </span>
      )}
    </div>
  );
}

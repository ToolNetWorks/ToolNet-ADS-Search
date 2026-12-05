"use client";

import React from "react";
import { Search, Image as ImageIcon, Film } from "lucide-react";
import { cn } from "@/lib/cn";

type InputMethod = "keyword" | "image" | "video_url";

interface SearchModeSwitcherProps {
  inputMethod: InputMethod;
  onMethodChange: (method: InputMethod) => void;
}

export function SearchModeSwitcher({ inputMethod, onMethodChange }: SearchModeSwitcherProps) {
  const modes: Array<{ id: InputMethod; label: string; icon: React.ReactNode }> = [
    { id: "keyword", label: "Từ khóa", icon: <Search className="h-3.5 w-3.5" /> },
    { id: "image", label: "Hình ảnh", icon: <ImageIcon className="h-3.5 w-3.5" /> },
    { id: "video_url", label: "Video / URL", icon: <Film className="h-3.5 w-3.5" /> },
  ];

  return (
    <div className="inline-flex rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] p-1" role="group" aria-label="Phương thức tìm kiếm">
      {modes.map((mode) => {
        const active = inputMethod === mode.id;
        return (
          <button
            key={mode.id}
            type="button"
            onClick={() => onMethodChange(mode.id)}
            className={cn(
              "inline-flex items-center gap-1.5 whitespace-nowrap rounded-md px-2 py-1.5 text-[11px] font-medium transition-colors sm:px-3 sm:text-xs",
              active
                ? "bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] shadow-xs"
                : "text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)]"
            )}
          >
            {mode.icon}
            {mode.label}
          </button>
        );
      })}
    </div>
  );
}

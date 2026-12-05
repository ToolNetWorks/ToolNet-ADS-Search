"use client";

import React from "react";
import { Film, Image as ImageIcon, Link2, X } from "lucide-react";
import { Button } from "@/components/ui";
import { cn } from "@/lib/cn";

type InputMethod = "keyword" | "image" | "video_url";

interface MediaInputProps {
  inputMethod: InputMethod;
  selectedFile: File | null;
  onFileChange: (file: File | null) => void;
  videoUrlInput: string;
  onVideoUrlChange: (value: string) => void;
  busy: boolean;
  onSubmit: (e: React.FormEvent) => void;
  onClearFile: () => void;
}

export function MediaInput({
  inputMethod,
  selectedFile,
  onFileChange,
  videoUrlInput,
  onVideoUrlChange,
  busy,
  onSubmit,
  onClearFile,
}: MediaInputProps) {
  if (inputMethod === "keyword") {
    return null;
  }

  return (
    <form onSubmit={onSubmit} className="space-y-3">
      {inputMethod === "image" && (
        <div className="flex flex-col gap-3 rounded-xl border border-dashed border-[var(--color-border-default)] bg-[var(--color-neutral-50)] p-4 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg bg-[var(--color-primary-subtle)] text-[var(--color-primary)]">
              <ImageIcon className="h-5 w-5" />
            </div>
            <div className="min-w-0 break-words">
              <div className="text-sm font-medium text-[var(--color-text-primary)]">
                Tải lên ảnh sản phẩm (JPEG/PNG/WebP tối đa 10 MiB)
              </div>
              <div className="text-xs text-[var(--color-text-tertiary)]">
                {selectedFile ? `Đã chọn: ${selectedFile.name}` : "Chưa chọn ảnh nào"}
              </div>
            </div>
          </div>
          <div className="flex min-w-0 flex-col items-start gap-2 sm:flex-row sm:items-center">
            <input
              type="file"
              accept="image/jpeg,image/png,image/webp"
              onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
              className={cn(
                "min-w-0 w-full text-xs text-[var(--color-text-secondary)]",
                "file:mr-2 file:rounded-md file:border file:border-[var(--color-border-hairline)] file:bg-[var(--color-bg-surface)] file:px-3 file:py-1.5 file:text-xs file:font-medium"
              )}
            />
            <Button type="submit" disabled={busy || !selectedFile} size="sm">
              {busy ? (
                <>
                  <svg
                    className="h-3.5 w-3.5 animate-spin"
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <circle
                      className="opacity-25"
                      cx="12"
                      cy="12"
                      r="10"
                      stroke="currentColor"
                      strokeWidth="4"
                    />
                    <path
                      className="opacity-75"
                      fill="currentColor"
                      d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                    />
                  </svg>
                  Đang xử lý...
                </>
              ) : (
                "Nhận diện & Tìm ADS"
              )}
            </Button>
            {selectedFile && (
              <button
                type="button"
                onClick={onClearFile}
                className="rounded-lg p-1.5 text-[var(--color-text-tertiary)] hover:bg-[var(--color-neutral-200)] hover:text-[var(--color-text-primary)] transition-colors"
                aria-label="Xóa ảnh đã chọn"
              >
                <X className="h-4 w-4" />
              </button>
            )}
          </div>
        </div>
      )}

      {inputMethod === "video_url" && (
        <div className="space-y-3 rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] p-4">
          <div className="grid gap-3 md:grid-cols-2">
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--color-text-secondary)]">
                Dán URL Reels / Video hợp lệ
              </label>
              <div className="relative">
                <Link2 className="pointer-events-none absolute left-3 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--color-text-quaternary)]" />
                <input
                  type="url"
                  value={videoUrlInput}
                  onChange={(e) => onVideoUrlChange(e.target.value)}
                  placeholder="https://www.instagram.com/reel/..."
                  className="w-full rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] py-2 pl-9 pr-3 text-sm text-[var(--color-text-primary)] placeholder:text-[var(--color-text-quaternary)] focus:border-[var(--color-focus)] focus:outline-none focus:ring-2 focus:ring-[var(--color-focus)]"
                />
              </div>
            </div>
            <div>
              <label className="mb-1.5 block text-xs font-medium text-[var(--color-text-secondary)]">
                Hoặc tải video local (MP4 / MOV / WebM)
              </label>
              <input
                type="file"
                accept="video/mp4,video/quicktime,video/webm"
                onChange={(e) => onFileChange(e.target.files?.[0] ?? null)}
                className={cn(
                  "w-full text-xs text-[var(--color-text-secondary)]",
                  "file:mr-2 file:rounded-md file:border file:border-[var(--color-border-hairline)] file:bg-[var(--color-bg-surface)] file:px-3 file:py-1.5 file:text-xs file:font-medium"
                )}
              />
            </div>
          </div>
          <div className="flex flex-col items-start justify-between gap-3 sm:flex-row sm:items-center">
            <span className="text-xs text-[var(--color-text-tertiary)]">
              Trích xuất tối đa 3–4 frame chính; chỉ hoạt động khi adapter & AI vision được bật.
            </span>
            <Button type="submit" disabled={busy || (!videoUrlInput.trim() && !selectedFile)} size="sm">
              {busy ? (
                <>
                  <svg
                    className="h-3.5 w-3.5 animate-spin"
                    xmlns="http://www.w3.org/2000/svg"
                    fill="none"
                    viewBox="0 0 24 24"
                    aria-hidden="true"
                  >
                    <circle
                      className="opacity-25"
                      cx="12"
                      cy="12"
                      r="10"
                      stroke="currentColor"
                      strokeWidth="4"
                    />
                    <path
                      className="opacity-75"
                      fill="currentColor"
                      d="M4 12a8 8 0 018-8V0C5.373 0 0 5.373 0 12h4zm2 5.291A7.962 7.962 0 014 12H0c0 3.042 1.135 5.824 3 7.938l3-2.647z"
                    />
                  </svg>
                  Đang xử lý...
                </>
              ) : (
                <>
                  <Film className="h-3.5 w-3.5" />
                  Phân tích Video & Tìm
                </>
              )}
            </Button>
          </div>
        </div>
      )}
    </form>
  );
}

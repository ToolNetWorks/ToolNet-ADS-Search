"use client";

import React from "react";
import { cn } from "@/lib/cn";

interface ErrorStateProps {
  title?: string;
  message: string;
  code?: string;
  retryAction?: React.ReactNode;
  onRetry?: () => void;
  className?: string;
  variant?: "inline" | "card" | "page";
}

const variantStyles = {
  inline: "rounded-lg border border-[var(--color-error-border)] bg-[var(--color-error-subtle)] p-3",
  card: "rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] p-6",
  page: "flex flex-col items-center justify-center min-h-[300px] px-4 text-center",
};

export function ErrorState({
  title = "Đã xảy ra lỗi",
  message,
  code,
  retryAction,
  onRetry,
  className,
  variant = "card",
}: ErrorStateProps) {
  const handleRetry = () => {
    onRetry?.();
  };

  return (
    <div className={cn(variantStyles[variant], className)} role="alert">
      {variant !== "inline" && (
        <div className="flex items-center justify-center w-12 h-12 rounded-full bg-[var(--color-error-subtle)] text-[var(--color-error)] mb-4 mx-auto">
          <svg className="h-7 w-7" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
          </svg>
        </div>
      )}
      <div className={variant === "inline" ? "flex items-start gap-3" : "space-y-2"}>
        {variant === "inline" && (
          <div className="flex-shrink-0 mt-0.5">
            <svg className="h-5 w-5 text-[var(--color-error)]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M12 9v2m0 4h.01m-6.938 4h13.856c1.54 0 2.502-1.667 1.732-3L13.732 4c-.77-1.333-2.694-1.333-3.464 0L3.34 16c-.77 1.333.192 3 1.732 3z" />
            </svg>
          </div>
        )}
        <div className={variant === "inline" ? "flex-1 min-w-0" : ""}>
          <h3 className={cn("font-semibold", variant === "inline" ? "text-sm" : "text-lg", "text-[var(--color-error-text)]")}>
            {title}
          </h3>
          <p className={cn("mt-1", variant === "inline" ? "text-sm" : "text-base", "text-[var(--color-error-text)]/90")}>
            {message}
          </p>
          {code && (
            <p className={cn("mt-2 font-mono", variant === "inline" ? "text-[11px]" : "text-xs", "text-[var(--color-text-tertiary)]")}>
              Mã lỗi: {code}
            </p>
          )}
          {(retryAction || onRetry) && (
            <div className="mt-4">
              {retryAction || (
                <button
                  type="button"
                  onClick={handleRetry}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--color-error)] px-3 py-1.5 text-xs font-medium text-[var(--color-error-on)] hover:bg-[var(--color-error-hover)]"
                >
                  <svg className="h-3.5 w-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15" />
                  </svg>
                  Thử lại
                </button>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

export function InlineError({ message, onDismiss, className }: { message: string; onDismiss?: () => void; className?: string }) {
  return (
    <ErrorState
      variant="inline"
      title="Lỗi"
      message={message}
      onRetry={onDismiss}
      retryAction={onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          className="flex-shrink-0 rounded-md p-1 text-[var(--color-error)] hover:bg-[var(--color-error-subtle)]"
          aria-label="Đóng"
        >
          <svg className="h-4 w-4" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M6 18L18 6M6 6l12 12" />
          </svg>
        </button>
      )}
      className={className}
    />
  );
}
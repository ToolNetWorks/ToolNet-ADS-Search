"use client";

import React from "react";
import { cn } from "@/lib/cn";

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: "default" | "primary" | "success" | "warning" | "error" | "info" | "outline" | "subtle";
  size?: "xs" | "sm" | "md";
  dot?: boolean;
  dotColor?: string;
}

const variantStyles = {
  default: "bg-[var(--color-neutral-100)] text-[var(--color-text-primary)] border border-[var(--color-border-hairline)]",
  primary: "bg-[var(--color-primary-subtle)] text-[var(--color-primary-text)] border border-[var(--color-primary-border)]",
  success: "bg-[var(--color-success-subtle)] text-[var(--color-success-text)] border border-[var(--color-success-border)]",
  warning: "bg-[var(--color-warning-subtle)] text-[var(--color-warning-text)] border border-[var(--color-warning-border)]",
  error: "bg-[var(--color-error-subtle)] text-[var(--color-error-text)] border border-[var(--color-error-border)]",
  info: "bg-[var(--color-info-subtle)] text-[var(--color-info-text)] border border-[var(--color-info-border)]",
  outline: "bg-transparent text-[var(--color-text-secondary)] border border-[var(--color-border-default)]",
  subtle: "bg-[var(--color-neutral-100)] text-[var(--color-text-secondary)] border border-transparent",
};

const sizeStyles = {
  xs: "px-1.5 py-0.5 text-[10px] gap-0.5",
  sm: "px-2 py-0.5 text-xs gap-1",
  md: "px-2.5 py-1 text-xs gap-1.5",
};

export function Badge({
  className,
  variant = "default",
  size = "sm",
  dot,
  dotColor,
  children,
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center font-medium rounded-full border",
        variantStyles[variant],
        sizeStyles[size],
        className
      )}
      {...props}
    >
      {dot && (
        <span
          className="h-1.5 w-1.5 rounded-full flex-shrink-0"
          style={{ backgroundColor: dotColor || "currentColor" }}
          aria-hidden="true"
        />
      )}
      {children}
    </span>
  );
}

export interface StatusBadgeProps {
  status: "active" | "inactive" | "pending" | "error" | "success" | "warning";
  label?: string;
  size?: "xs" | "sm" | "md";
}

export function StatusBadge({ status, label, size = "sm" }: StatusBadgeProps) {
  const config: Record<string, { variant: BadgeProps["variant"]; dot: boolean; defaultLabel: string }> = {
    active: { variant: "success", dot: true, defaultLabel: "Đang hoạt động" },
    inactive: { variant: "default", dot: false, defaultLabel: "Tạm dừng" },
    pending: { variant: "warning", dot: true, defaultLabel: "Đang xử lý" },
    error: { variant: "error", dot: true, defaultLabel: "Lỗi" },
    success: { variant: "success", dot: false, defaultLabel: "Thành công" },
    warning: { variant: "warning", dot: true, defaultLabel: "Cảnh báo" },
  };

  const { variant, dot, defaultLabel } = config[status] || config.inactive;

  return <Badge variant={variant} size={size} dot={dot}>{label || defaultLabel}</Badge>;
}
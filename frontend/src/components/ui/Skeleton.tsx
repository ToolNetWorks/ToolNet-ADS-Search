"use client";

import React from "react";
import { cn } from "@/lib/cn";

interface SkeletonProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: "text" | "circular" | "rectangular" | "card";
  width?: string | number;
  height?: string | number;
  lines?: number;
}

export function Skeleton({
  className,
  variant = "text",
  width,
  height,
  lines,
  ...props
}: SkeletonProps) {
  if (variant === "card") {
    return (
      <div className={cn("space-y-4", className)} {...props}>
        <div className="flex items-center gap-3">
          <Skeleton variant="circular" width={40} height={40} />
          <div className="space-y-2 flex-1">
            <Skeleton variant="text" width="40%" height={16} />
            <Skeleton variant="text" width="30%" height={12} />
          </div>
        </div>
        <Skeleton variant="rectangular" width="100%" height={180} />
        <div className="flex items-center gap-2">
          <Skeleton variant="text" width={80} height={12} />
          <Skeleton variant="text" width={60} height={12} />
          <Skeleton variant="text" width={50} height={12} />
        </div>
        <div className="space-y-2">
          {[...Array(lines ?? 3)].map((_, i) => (
            <Skeleton key={i} variant="text" width={i === (lines ?? 3) - 1 ? "60%" : "100%"} height={12} />
          ))}
        </div>
        <div className="flex items-center gap-2 pt-2 border-t border-[var(--color-border-hairline)]">
          <Skeleton variant="text" width={100} height={28} />
          <Skeleton variant="text" width={100} height={28} />
          <Skeleton variant="text" width={100} height={28} />
        </div>
      </div>
    );
  }

  if (lines && lines > 1) {
    return (
      <div className={cn("space-y-2", className)} {...props}>
        {[...Array(lines)].map((_, i) => (
          <Skeleton
            key={i}
            variant="text"
            width={i === lines - 1 ? "70%" : "100%"}
            height={14}
          />
        ))}
      </div>
    );
  }

  const baseStyles = "bg-[var(--color-neutral-200)] rounded animate-pulse";
  const variantStyles = {
    text: "h-3.5",
    circular: "rounded-full",
    rectangular: "rounded-lg",
  };

  return (
    <div
      className={cn(baseStyles, variantStyles[variant], className)}
      style={{
        width: width ? (typeof width === "number" ? `${width}px` : width) : undefined,
        height: height ? (typeof height === "number" ? `${height}px` : height) : undefined,
      }}
      {...props}
    />
  );
}

export function TableSkeleton({ rows = 5, columns = 5 }: { rows?: number; columns?: number }) {
  return (
    <div className="rounded-xl border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] overflow-hidden">
      <div className="overflow-x-auto">
        <table className="w-full">
          <thead>
            <tr className="border-b border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)]">
              {[...Array(columns)].map((_, i) => (
                <th key={i} className="px-4 py-3 text-left">
                  <Skeleton variant="text" width="80%" height={12} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {[...Array(rows)].map((_, rowIndex) => (
              <tr key={rowIndex} className="border-b border-[var(--color-border-hairline)] last:border-0">
                {[...Array(columns)].map((_, colIndex) => (
                  <td key={colIndex} className="px-4 py-3">
                    <Skeleton variant="text" width="90%" height={14} />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function GridSkeleton({ items = 6, cols = 3, className }: { items?: number; cols?: number; className?: string }) {
  return (
    <div className={className ?? cn("grid gap-4", `grid-cols-1 sm:grid-cols-2 lg:grid-cols-${cols}`)}>
      {[...Array(items)].map((_, i) => (
        <Skeleton key={i} variant="card" />
      ))}
    </div>
  );
}

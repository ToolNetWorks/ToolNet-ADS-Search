"use client";

import React from "react";
import * as TabsPrimitive from "@radix-ui/react-tabs";
import { cn } from "@/lib/cn";

interface TabsProps extends React.ComponentPropsWithoutRef<typeof TabsPrimitive.Root> {
  variant?: "line" | "enclosed" | "soft" | "pills";
}

const variantStyles = {
  line: "border-b border-[var(--color-border-hairline)]",
  enclosed: "",
  soft: "",
  pills: "",
};

const triggerVariantStyles = {
  line: "bg-transparent text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] data-[state=active]:text-[var(--color-primary)] data-[state=active]:border-b-2 data-[state=active]:border-[var(--color-primary)]",
  enclosed: "border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-50)] data-[state=active]:bg-[var(--color-primary)] data-[state=active]:text-[var(--color-primary-on)] data-[state=active]:border-[var(--color-primary)]",
  soft: "bg-transparent text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-100)] data-[state=active]:bg-[var(--color-primary-subtle)] data-[state=active]:text-[var(--color-primary-text)]",
  pills: "bg-[var(--color-neutral-100)] text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-200)] data-[state=active]:bg-[var(--color-primary)] data-[state=active]:text-[var(--color-primary-on)]",
};

const triggerBaseStyles = "inline-flex items-center justify-center gap-1.5 px-3 py-2 text-sm font-medium rounded-md transition-all duration-120 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus)] focus-visible:ring-offset-2 disabled:opacity-50 disabled:cursor-not-allowed";

export function Tabs({ className, variant = "line", children, ...props }: TabsProps) {
  return (
    <TabsPrimitive.Root
      className={cn(variantStyles[variant], className)}
      {...props}
    >
      {children}
    </TabsPrimitive.Root>
  );
}

export function TabsList({ className, variant = "line", ...props }: React.ComponentPropsWithoutRef<typeof TabsPrimitive.List> & { variant?: "line" | "enclosed" | "soft" | "pills" }) {
  const baseListStyles = {
    line: "inline-flex h-9 items-center bg-transparent",
    enclosed: "inline-flex h-9 items-center gap-1 bg-[var(--color-neutral-100)] rounded-lg p-1",
    soft: "inline-flex h-9 items-center gap-1",
    pills: "inline-flex h-9 items-center gap-1",
  };

  return (
    <TabsPrimitive.List
      className={cn(
        "flex",
        baseListStyles[variant],
        className
      )}
      {...props}
    />
  );
}

interface TabsTriggerProps extends React.ComponentPropsWithoutRef<typeof TabsPrimitive.Trigger> {
  variant?: "line" | "enclosed" | "soft" | "pills";
  icon?: React.ReactNode;
  badge?: React.ReactNode;
}

export function TabsTrigger({ className, variant = "line", icon, badge, children, ...props }: TabsTriggerProps) {
  return (
    <TabsPrimitive.Trigger
      className={cn(
        triggerBaseStyles,
        triggerVariantStyles[variant],
        variant === "line" ? "rounded-none" : "rounded-md",
        className
      )}
      {...props}
    >
      {icon && <span className="h-4 w-4 flex-shrink-0" aria-hidden="true">{icon}</span>}
      {children}
      {badge && <span className="ml-1 flex h-5 min-w-5 items-center justify-center rounded-full px-1.5 text-[10px] font-medium bg-[var(--color-neutral-200)] text-[var(--color-text-secondary)] data-[state=active]:bg-[var(--color-primary-on)] data-[state=active]:text-[var(--color-primary)]">{badge}</span>}
    </TabsPrimitive.Trigger>
  );
}

export function TabsContent({ className, ...props }: React.ComponentPropsWithoutRef<typeof TabsPrimitive.Content>) {
  return (
    <TabsPrimitive.Content
      className={cn("mt-4 focus:outline-none animate-fade-in", className)}
      {...props}
    />
  );
}
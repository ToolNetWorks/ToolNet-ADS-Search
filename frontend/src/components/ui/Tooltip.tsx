"use client";

import React from "react";
import * as TooltipPrimitive from "@radix-ui/react-tooltip";
import { cn } from "@/lib/cn";

interface TooltipProps extends React.ComponentPropsWithoutRef<typeof TooltipPrimitive.Provider> {
  children: React.ReactNode;
}

export function TooltipProvider({ children, delayDuration = 300, skipDelayDuration = 100, ...props }: TooltipProps) {
  return (
    <TooltipPrimitive.Provider delayDuration={delayDuration} skipDelayDuration={skipDelayDuration} {...props}>
      {children}
    </TooltipPrimitive.Provider>
  );
}

interface TooltipTriggerProps extends React.ComponentPropsWithoutRef<typeof TooltipPrimitive.Trigger> {
  asChild?: boolean;
}

export function TooltipTrigger({ asChild = true, children, ...props }: TooltipTriggerProps) {
  if (asChild) {
    return <TooltipPrimitive.Trigger asChild {...props}>{children}</TooltipPrimitive.Trigger>;
  }
  return <TooltipPrimitive.Trigger {...props}>{children}</TooltipPrimitive.Trigger>;
}

interface TooltipContentProps extends React.ComponentPropsWithoutRef<typeof TooltipPrimitive.Content> {
  side?: "top" | "right" | "bottom" | "left";
  align?: "start" | "center" | "end";
  sideOffset?: number;
}

export function TooltipContent({ className, side = "top", align = "center", sideOffset = 6, ...props }: TooltipContentProps) {
  return (
    <TooltipPrimitive.Portal>
      <TooltipPrimitive.Content
        className={cn(
          "z-[var(--z-tooltip)] max-w-xs rounded-lg bg-[var(--color-neutral-900)] px-3 py-2 text-xs font-medium text-white shadow-[var(--shadow-lg)]",
          "animate-fade-in",
          "focus:outline-none",
          "data-[side=top]:animate-slide-in-from-bottom",
          "data-[side=bottom]:animate-slide-in-from-top",
          className
        )}
        side={side}
        align={align}
        sideOffset={sideOffset}
        {...props}
      >
        <TooltipPrimitive.Arrow className="fill-[var(--color-neutral-900)] h-2 w-2" />
        {props.children}
      </TooltipPrimitive.Content>
    </TooltipPrimitive.Portal>
  );
}

export function Tooltip({ children, content, ...props }: { children: React.ReactElement; content: React.ReactNode } & TooltipContentProps) {
  return (
    <TooltipProvider>
      <TooltipPrimitive.Root {...props}>
        <TooltipTrigger asChild>{children}</TooltipTrigger>
        <TooltipContent>{content}</TooltipContent>
      </TooltipPrimitive.Root>
    </TooltipProvider>
  );
}
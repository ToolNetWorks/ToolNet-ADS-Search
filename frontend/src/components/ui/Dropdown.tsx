"use client";

import React from "react";
import * as DropdownMenuPrimitive from "@radix-ui/react-dropdown-menu";
import { Check, ChevronRight } from "lucide-react";
import { cn } from "@/lib/cn";

interface DropdownProps {
  children: React.ReactNode;
  trigger: React.ReactElement;
  align?: "start" | "center" | "end";
  sideOffset?: number;
}

export function Dropdown({
  children,
  trigger,
  align = "start",
  sideOffset = 4,
}: DropdownProps) {
  return (
    <DropdownMenuPrimitive.Root>
      <DropdownMenuPrimitive.Trigger asChild>
        {trigger}
      </DropdownMenuPrimitive.Trigger>
      <DropdownMenuPrimitive.Portal>
        <DropdownMenuPrimitive.Content
          className={cn(
            "z-[var(--z-dropdown)] min-w-[180px] rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] shadow-[var(--shadow-lg)]",
            "animate-slide-in-from-top",
            "focus:outline-none"
          )}
          align={align}
          sideOffset={sideOffset}
        >
          <DropdownMenuPrimitive.Group className="py-1">{children}</DropdownMenuPrimitive.Group>
        </DropdownMenuPrimitive.Content>
      </DropdownMenuPrimitive.Portal>
    </DropdownMenuPrimitive.Root>
  );
}

interface DropdownItemProps extends React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Item> {
  icon?: React.ReactNode;
  shortcut?: string;
  disabled?: boolean;
}

export function DropdownItem({ className, icon, shortcut, disabled, children, asChild, ...props }: DropdownItemProps) {
  return (
    <DropdownMenuPrimitive.Item
      className={cn(
        "relative flex w-full cursor-default items-center gap-2 rounded-sm px-3 py-2 text-sm",
        "text-[var(--color-text-primary)]",
        "focus:bg-[var(--color-primary-subtle)] focus:text-[var(--color-primary-text)] focus:outline-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        className
      )}
      disabled={disabled}
      asChild={asChild}
      {...props}
    >
      {asChild ? children : <>
        {icon && <span className="h-4 w-4 flex-shrink-0">{icon}</span>}
        <span className="truncate flex-1">{children}</span>
        {shortcut && <span className="ml-auto text-[11px] text-[var(--color-text-quaternary)]">{shortcut}</span>}
      </>}
    </DropdownMenuPrimitive.Item>
  );
}

interface DropdownCheckboxItemProps extends React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.CheckboxItem> {
  icon?: React.ReactNode;
}

export function DropdownCheckboxItem({ className, icon, children, ...props }: DropdownCheckboxItemProps) {
  return (
    <DropdownMenuPrimitive.CheckboxItem
      className={cn(
        "relative flex w-full cursor-default items-center gap-2 rounded-sm px-3 py-2 text-sm",
        "text-[var(--color-text-primary)]",
        "focus:bg-[var(--color-primary-subtle)] focus:text-[var(--color-primary-text)] focus:outline-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        className
      )}
      {...props}
    >
      <DropdownMenuPrimitive.ItemIndicator className="flex h-4 w-4 items-center justify-center text-[var(--color-primary)]">
        <Check className="h-3.5 w-3.5" />
      </DropdownMenuPrimitive.ItemIndicator>
      {icon && <span className="h-4 w-4 flex-shrink-0">{icon}</span>}
      <span className="truncate flex-1">{children}</span>
    </DropdownMenuPrimitive.CheckboxItem>
  );
}

type DropdownRadioGroupProps = React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.RadioGroup>;

export function DropdownRadioGroup({ className, children, ...props }: DropdownRadioGroupProps) {
  return (
    <DropdownMenuPrimitive.RadioGroup className={cn("py-1", className)} {...props}>
      {children}
    </DropdownMenuPrimitive.RadioGroup>
  );
}

interface DropdownRadioItemProps extends React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.RadioItem> {
  icon?: React.ReactNode;
}

export function DropdownRadioItem({ className, icon, children, ...props }: DropdownRadioItemProps) {
  return (
    <DropdownMenuPrimitive.RadioItem
      className={cn(
        "relative flex w-full cursor-default items-center gap-2 rounded-sm px-3 py-2 text-sm",
        "text-[var(--color-text-primary)]",
        "focus:bg-[var(--color-primary-subtle)] focus:text-[var(--color-primary-text)] focus:outline-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        className
      )}
      {...props}
    >
      <DropdownMenuPrimitive.ItemIndicator className="flex h-4 w-4 items-center justify-center text-[var(--color-primary)]">
        <Check className="h-3.5 w-3.5" />
      </DropdownMenuPrimitive.ItemIndicator>
      {icon && <span className="h-4 w-4 flex-shrink-0">{icon}</span>}
      <span className="truncate flex-1">{children}</span>
    </DropdownMenuPrimitive.RadioItem>
  );
}

export function DropdownSeparator() {
  return (
    <DropdownMenuPrimitive.Separator className="h-px bg-[var(--color-border-hairline)] my-1" />
  );
}

export function DropdownLabel({ className, children, ...props }: React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.Label>) {
  return (
    <DropdownMenuPrimitive.Label
      className={cn("px-3 py-1.5 text-xs font-medium text-[var(--color-text-tertiary)] uppercase tracking-wider", className)}
      {...props}
    >
      {children}
    </DropdownMenuPrimitive.Label>
  );
}

interface DropdownSubTriggerProps extends React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.SubTrigger> {
  icon?: React.ReactNode;
}

export function DropdownSubTrigger({ className, icon, children, ...props }: DropdownSubTriggerProps) {
  return (
    <DropdownMenuPrimitive.SubTrigger
      className={cn(
        "relative flex w-full cursor-default items-center gap-2 rounded-sm px-3 py-2 text-sm",
        "text-[var(--color-text-primary)]",
        "focus:bg-[var(--color-primary-subtle)] focus:text-[var(--color-primary-text)] focus:outline-none",
        "disabled:opacity-50 disabled:cursor-not-allowed",
        className
      )}
      {...props}
    >
      {icon && <span className="h-4 w-4 flex-shrink-0">{icon}</span>}
      <span className="truncate flex-1">{children}</span>
      <ChevronRight className="ml-auto h-4 w-4 text-[var(--color-text-quaternary)]" />
    </DropdownMenuPrimitive.SubTrigger>
  );
}

export function DropdownSubContent({ className, children, ...props }: React.ComponentPropsWithoutRef<typeof DropdownMenuPrimitive.SubContent>) {
  return (
    <DropdownMenuPrimitive.SubContent
      className={cn(
        "z-[var(--z-dropdown)] min-w-[180px] rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] shadow-[var(--shadow-lg)]",
        "animate-slide-in-from-top",
        className
      )}
      {...props}
    >
      <DropdownMenuPrimitive.Group className="py-1">{children}</DropdownMenuPrimitive.Group>
    </DropdownMenuPrimitive.SubContent>
  );
}

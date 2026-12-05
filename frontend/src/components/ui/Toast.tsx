"use client";

import React, { createContext, useContext, ReactNode } from "react";
import { Toaster, toast as sonnerToast, type ExternalToast } from "sonner";

export type ToastVariant = "success" | "warning" | "error" | "info" | "loading";

export interface ToastOptions {
  title: string;
  description?: string;
  variant?: ToastVariant;
  duration?: number;
  action?: ReactNode;
  onAction?: () => void;
}

interface ToastContextValue {
  toast: (options: ToastOptions) => string | number;
  dismiss: (id: string | number) => void;
}

const ToastContext = createContext<ToastContextValue | null>(null);

export function ToastProvider({ children }: { children: ReactNode }) {
  return (
    <ToastContext.Provider value={{
      toast: (options: ToastOptions) => {
        const { variant = "success", duration = 4000, action, onAction, ...rest } = options;
        const toastFn = sonnerToast[variant] || sonnerToast;
        return toastFn(rest.title, {
          description: rest.description,
          duration,
          action: action && onAction ? {
            label: typeof action === "string" ? action : "Thử lại",
            onClick: onAction,
          } : undefined,
        } as ExternalToast);
      },
      dismiss: (id: string | number) => sonnerToast.dismiss(id),
    }}>
      {children}
      <Toaster
        position="bottom-right"
        theme="system"
        className="z-[var(--z-toast)]"
        toastOptions={{
          classNames: {
            toast: "rounded-lg border bg-[var(--color-bg-surface)] shadow-[var(--shadow-lg)]",
            title: "text-sm font-semibold text-[var(--color-text-primary)]",
            description: "text-sm text-[var(--color-text-secondary)]",
            actionButton: "rounded-md bg-[var(--color-primary)] text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]",
            closeButton: "text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)]",
          },
        }}
      />
    </ToastContext.Provider>
  );
}

export function useToast() {
  const context = useContext(ToastContext);
  if (!context) {
    throw new Error("useToast must be used within a ToastProvider");
  }
  return context;
}

export function useToastHelpers() {
  const { toast, dismiss } = useToast();
  return {
    success: (title: string, description?: string, options?: Partial<ToastOptions>) =>
      toast({ title, description, variant: "success", ...options }),
    error: (title: string, description?: string, options?: Partial<ToastOptions>) =>
      toast({ title, description, variant: "error", ...options }),
    warning: (title: string, description?: string, options?: Partial<ToastOptions>) =>
      toast({ title, description, variant: "warning", ...options }),
    info: (title: string, description?: string, options?: Partial<ToastOptions>) =>
      toast({ title, description, variant: "info", ...options }),
    loading: (title: string, description?: string, options?: Partial<ToastOptions>) =>
      toast({ title, description, variant: "loading", ...options }),
    dismiss,
  };
}

// Re-export sonner's toast for direct use if needed
export { sonnerToast as toast };
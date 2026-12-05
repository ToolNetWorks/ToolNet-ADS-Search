"use client";

import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { cn } from "@/lib/cn";

export interface ModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title?: string;
  description?: string;
  children: React.ReactNode;
  size?: "sm" | "md" | "lg" | "xl" | "full";
  showClose?: boolean;
  returnFocusRef?: React.RefObject<HTMLElement | null>;
}

const sizeStyles = {
  sm: "max-w-sm",
  md: "max-w-md",
  lg: "max-w-lg",
  xl: "max-w-xl",
  full: "max-w-[90vw]",
};

export function Modal({
  open,
  onOpenChange,
  title,
  description,
  children,
  size = "md",
  showClose = true,
  returnFocusRef,
}: ModalProps) {
  return (
    <DialogPrimitive.Root open={open} onOpenChange={onOpenChange}>
      <DialogPrimitive.Portal>
        <DialogPrimitive.Overlay className="fixed inset-0 z-[var(--z-modal)] bg-black/40 backdrop-blur-sm animate-fade-in" />
        <DialogPrimitive.Content
          onCloseAutoFocus={event => {
            if (!returnFocusRef?.current) return;
            event.preventDefault();
            returnFocusRef.current.focus();
          }}
          className={cn(
            "fixed z-[calc(var(--z-modal)+1)] left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 w-full max-h-[85vh]",
            "rounded-2xl bg-[var(--color-bg-surface)] shadow-[var(--shadow-xl)] animate-slide-in-from-bottom",
            "focus:outline-none",
            sizeStyles[size]
          )}
        >
          {(title || showClose) && (
            <div className="flex items-start justify-between gap-4 border-b border-[var(--color-border-hairline)] px-6 py-4">
              <div>
                {title && (
                  <DialogPrimitive.Title className="text-lg font-semibold text-[var(--color-text-primary)]">
                    {title}
                  </DialogPrimitive.Title>
                )}
                {description && (
                  <DialogPrimitive.Description className="mt-1 text-sm text-[var(--color-text-secondary)]">
                    {description}
                  </DialogPrimitive.Description>
                )}
              </div>
              {showClose && (
                <DialogPrimitive.Close
                  className={cn(
                    "flex h-8 w-8 shrink-0 items-center justify-center rounded-lg",
                    "text-[var(--color-text-tertiary)]",
                    "hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)]",
                    "transition-colors duration-120 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus)]"
                  )}
                  aria-label="Đóng"
                >
                  <X className="h-4 w-4" />
                </DialogPrimitive.Close>
              )}
            </div>
          )}
          <div className="px-6 py-4">{children}</div>
        </DialogPrimitive.Content>
      </DialogPrimitive.Portal>
    </DialogPrimitive.Root>
  );
}

export interface ConfirmModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmText?: string;
  cancelText?: string;
  onConfirm: () => void;
  variant?: "destructive" | "primary";
  loading?: boolean;
}

export function ConfirmModal({
  open,
  onOpenChange,
  title,
  description,
  confirmText = "Xác nhận",
  cancelText = "Hủy",
  onConfirm,
  variant = "primary",
  loading = false,
}: ConfirmModalProps) {
  const handleConfirm = () => {
    onConfirm();
    onOpenChange(false);
  };

  return (
    <Modal open={open} onOpenChange={onOpenChange} title={title} size="sm">
      <p className="text-sm text-[var(--color-text-secondary)]">{description}</p>
      <div className="mt-6 flex justify-end gap-3">
        <button
          type="button"
          onClick={() => onOpenChange(false)}
          disabled={loading}
          className="h-9 px-4 text-sm font-medium rounded-lg border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] text-[var(--color-text-primary)] hover:bg-[var(--color-neutral-100)] disabled:opacity-50"
        >
          {cancelText}
        </button>
        <button
          type="button"
          onClick={handleConfirm}
          disabled={loading}
          className={cn(
            "h-9 px-4 text-sm font-medium rounded-lg",
            variant === "destructive"
              ? "bg-[var(--color-error)] text-[var(--color-error-on)] hover:bg-[var(--color-error-hover)]"
              : "bg-[var(--color-primary)] text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]"
          )}
        >
          {loading ? "Đang xử lý..." : confirmText}
        </button>
      </div>
    </Modal>
  );
}
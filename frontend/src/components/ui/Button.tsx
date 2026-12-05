"use client";

import React, { forwardRef } from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

const buttonVariants = cva(
  "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-all duration-120 ease-out focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-offset-2 disabled:pointer-events-none disabled:opacity-50 active:scale-[0.98]",
  {
    variants: {
      variant: {
        primary: [
          "bg-[var(--color-primary)] text-[var(--color-primary-on)]",
          "hover:bg-[var(--color-primary-hover)] active:bg-[var(--color-primary-active)]",
          "focus-visible:ring-[var(--color-primary)]",
        ],
        secondary: [
          "bg-[var(--color-neutral-100)] text-[var(--color-text-primary)] border border-[var(--color-border-hairline)]",
          "hover:bg-[var(--color-neutral-200)] active:bg-[var(--color-neutral-300)]",
          "focus-visible:ring-[var(--color-neutral-400)]",
        ],
        outline: [
          "bg-transparent text-[var(--color-text-primary)] border border-[var(--color-border-default)]",
          "hover:bg-[var(--color-neutral-50)] active:bg-[var(--color-neutral-100)]",
          "focus-visible:ring-[var(--color-neutral-400)]",
        ],
        ghost: [
          "bg-transparent text-[var(--color-text-secondary)]",
          "hover:bg-[var(--color-neutral-100)] active:bg-[var(--color-neutral-200)]",
          "focus-visible:ring-[var(--color-neutral-400)]",
        ],
        destructive: [
          "bg-[var(--color-error)] text-[var(--color-error-on)]",
          "hover:bg-[var(--color-error-hover)] active:bg-[var(--color-error-active)]",
          "focus-visible:ring-[var(--color-error)]",
        ],
        subtle: [
          "bg-[var(--color-primary-subtle)] text-[var(--color-primary-text)] border border-[var(--color-primary-border)]",
          "hover:bg-[var(--color-brand-100)] active:bg-[var(--color-brand-200)]",
          "focus-visible:ring-[var(--color-primary)]",
        ],
      },
      size: {
        xs: "h-7 px-2.5 text-xs gap-1",
        sm: "h-8 px-3 text-xs gap-1.5",
        md: "h-9 px-4 text-sm gap-2",
        lg: "h-10 px-5 text-base gap-2",
        xl: "h-12 px-6 text-lg gap-2.5",
        icon: "h-8 w-8 p-0",
        "icon-sm": "h-7 w-7 p-0",
        "icon-lg": "h-10 w-10 p-0",
      },
      fullWidth: {
        true: "w-full",
      },
    },
    defaultVariants: {
      variant: "primary",
      size: "md",
    },
    compoundVariants: [
      {
        variant: "ghost",
        size: "icon",
        className: "text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)]",
      },
    ],
  }
);

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement>,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
  loading?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, fullWidth, asChild, loading, children, disabled, ...props }, ref) => {
    const Comp = asChild ? Slot : "button";

    return (
      <Comp
        ref={ref}
        className={buttonVariants({ variant, size, fullWidth, className })}
        disabled={disabled || loading}
        aria-busy={loading}
        {...props}
      >
        {loading ? (
          <>
            <svg
              className="h-4 w-4 animate-spin"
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
            <span className="sr-only">Đang xử lý...</span>
          </>
        ) : (
          children
        )}
      </Comp>
    );
  }
);

Button.displayName = "Button";
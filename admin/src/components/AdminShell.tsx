"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  BarChart3,
  CreditCard,
  FileText,
  LogIn,
  LogOut,
  Menu,
  Shield,
  Sliders,
  Users,
  Wallet,
  X,
} from "lucide-react";
import { useAdminAuth } from "@/context/AdminAuthContext";

const ADMIN_NAV = [
  { href: "/", label: "Tổng quan & Hạn mức", icon: Activity },
  { href: "/users", label: "Người dùng & Tenant", icon: Users },
  { href: "/plans", label: "Cấu hình Gói dịch vụ", icon: CreditCard },
  { href: "/benchmarks", label: "Benchmark Database", icon: BarChart3 },
  { href: "/policies", label: "Collector & Retention", icon: Sliders },
  { href: "/payments", label: "Thanh toán & Webhooks", icon: Wallet },
  { href: "/audit", label: "Nhật ký Audit", icon: FileText },
];

export function AdminShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [open, setOpen] = useState(false);
  const { admin, logout } = useAdminAuth();

  const navContent = (
    <div className="flex h-full flex-col justify-between">
      <div className="space-y-6">
        <Link href="/" onClick={() => setOpen(false)} className="flex items-center gap-2.5 px-2 pt-1">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-zinc-950 text-white">
            <Shield className="h-4 w-4" />
          </div>
          <div>
            <div className="text-sm font-semibold text-zinc-950">ToolNet Admin</div>
            <div className="text-[11px] text-zinc-500">Operations Console</div>
          </div>
        </Link>

        <nav className="space-y-1">
          {ADMIN_NAV.map((item) => {
            const Icon = item.icon;
            const active =
              item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setOpen(false)}
                className={`flex items-center gap-3 rounded-lg px-3 py-2 text-xs font-medium ${
                  active
                    ? "bg-zinc-950 text-white"
                    : "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-950"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span>{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="border-t border-zinc-200 pt-4">
        {admin ? (
          <div className="flex items-center justify-between px-2">
            <div className="min-w-0">
              <div className="truncate text-xs font-semibold text-zinc-950">{admin.full_name}</div>
              <div className="truncate text-[11px] text-zinc-500">{admin.email}</div>
            </div>
            <button
              type="button"
              onClick={() => void logout()}
              title="Đăng xuất Admin"
              className="rounded p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-950"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <Link
            href="/login"
            onClick={() => setOpen(false)}
            className="flex items-center justify-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-950 hover:bg-zinc-50"
          >
            <LogIn className="h-3.5 w-3.5" /> Đăng nhập Admin
          </Link>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-zinc-50 text-zinc-950">
      <aside className="hidden w-60 shrink-0 border-r border-zinc-200 bg-white p-4 lg:sticky lg:top-0 lg:block lg:h-screen">
        {navContent}
      </aside>

      {open && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div className="fixed inset-0 bg-black/30" onClick={() => setOpen(false)} />
          <aside className="relative z-10 w-64 bg-white p-4 shadow-xl">
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="absolute right-3 top-3 rounded p-1 text-zinc-500"
            >
              <X className="h-4 w-4" />
            </button>
            {navContent}
          </aside>
        </div>
      )}

      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-zinc-200 bg-white px-4 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setOpen(true)}
              className="rounded border border-zinc-200 p-1.5 lg:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>
            <span className="text-xs font-semibold text-zinc-950">
              ToolNet ADS Search — Admin Governance
            </span>
          </div>
          <span className="rounded border border-zinc-200 bg-zinc-50 px-2.5 py-1 text-[11px] font-medium text-zinc-600">
            Zero Secrets Mode • Backend Authoritative RBAC
          </span>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}

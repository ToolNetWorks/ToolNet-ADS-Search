"use client";

import React, { useState } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Bookmark,
  Compass,
  CreditCard,
  Globe,
  History,
  Layers,
  LayoutGrid,
  LogIn,
  LogOut,
  Menu,
  Package,
  Search,
  Sparkles,
  UserCircle2,
  X,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";

const NAV_ITEMS = [
  { href: "/", label: "Tìm kiếm & Thư viện ADS", icon: Search },
  { href: "/winning-products", label: "Sản phẩm WIN", icon: Package },
  { href: "/competitors", label: "Domain & Fanpage", icon: Globe },
  { href: "/campaigns", label: "Campaign Builder", icon: Layers },
  { href: "/favorites", label: "Quảng cáo đã lưu", icon: Bookmark },
  { href: "/history", label: "Lịch sử tìm kiếm", icon: History },
  { href: "/account", label: "Tài khoản & Gói dịch vụ", icon: CreditCard },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [mobileOpen, setMobileOpen] = useState(false);
  const { authenticated, user, tenant, subscription, usage, logout } = useAuth();

  const searchUsage = usage?.operations.find((op) => op.operation_kind === "search");
  const planName = subscription?.plan.display_name ?? (authenticated ? "Chưa kích hoạt gói" : "Chưa đăng nhập");
  const usageRatio = searchUsage?.daily_limit
    ? searchUsage.used_today / searchUsage.daily_limit
    : 0;
  const quotaColor = usageRatio >= 0.9 ? "#DC2626" : usageRatio >= 0.7 ? "#F59E0B" : "#16A34A";

  const navBody = (
    <div className="flex h-full flex-col justify-between">
      <div className="space-y-6">
        <div className="flex items-center justify-between px-3 pt-1">
          <Link href="/" className="flex items-center gap-2.5 text-zinc-950" onClick={() => setMobileOpen(false)}>
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-zinc-950 text-white">
              <Compass className="h-4 w-4" />
            </div>
            <div>
              <div className="text-sm font-semibold tracking-tight">ToolNet ADS</div>
              <div className="text-[11px] text-zinc-500">Intelligence Suite</div>
            </div>
          </Link>
        </div>

        <nav className="space-y-1">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon;
            const active =
              item.href === "/"
                ? pathname === "/" || pathname.startsWith("/ads/")
                : pathname.startsWith(item.href);
            return (
              <Link
                key={item.href}
                href={item.href}
                onClick={() => setMobileOpen(false)}
                className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium ${
                  active
                    ? "bg-zinc-950 text-white"
                    : "text-zinc-600 hover:bg-zinc-100 hover:text-zinc-950"
                }`}
              >
                <Icon className="h-4 w-4 shrink-0" />
                <span className="truncate">{item.label}</span>
              </Link>
            );
          })}
        </nav>
      </div>

      <div className="space-y-3 border-t border-zinc-200 pt-4">
        <div className="rounded-lg border border-zinc-200 bg-zinc-50 p-3">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-zinc-500">Gói hiện tại</span>
            <span className="rounded border border-zinc-300 bg-white px-1.5 py-0.5 text-[11px] font-medium text-zinc-900">
              {planName}
            </span>
          </div>
          {searchUsage && (
            <div className="mt-2 space-y-1.5 text-xs text-zinc-600 tabular-nums">
              <div className="flex items-center justify-between">
                <span>Quota hôm nay</span>
                <span className="font-medium text-zinc-900">
                  {searchUsage.used_today} /{" "}
                  {searchUsage.daily_limit === null ? "Fair-use" : searchUsage.daily_limit}
                </span>
              </div>
              {searchUsage.daily_limit !== null && searchUsage.daily_limit > 0 && (
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-200">
                  <div
                    className="h-full transition-[width]"
                    style={{
                      width: `${Math.min(100, Math.round((searchUsage.used_today / searchUsage.daily_limit) * 100))}%`,
                      backgroundColor: quotaColor,
                    }}
                  />
                </div>
              )}
            </div>
          )}
          <Link
            href="/account"
            onClick={() => setMobileOpen(false)}
            className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-md border border-zinc-900 bg-zinc-900 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
          >
            <Sparkles className="h-3.5 w-3.5" />
            Nâng cấp & Quản lý hạn mức
          </Link>
        </div>

        {authenticated && user ? (
          <div className="flex items-center justify-between px-2">
            <div className="min-w-0">
              <div className="truncate text-xs font-semibold text-zinc-900">{user.full_name}</div>
              <div className="truncate text-[11px] text-zinc-500">{tenant?.name ?? user.email}</div>
            </div>
            <button
              type="button"
              onClick={() => void logout(false)}
              title="Đăng xuất"
              className="rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-950"
            >
              <LogOut className="h-4 w-4" />
            </button>
          </div>
        ) : (
          <Link
            href="/login"
            onClick={() => setMobileOpen(false)}
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-zinc-300 bg-white px-3 py-2 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
          >
            <LogIn className="h-3.5 w-3.5" />
            Đăng nhập Workspace
          </Link>
        )}
      </div>
    </div>
  );

  return (
    <div className="flex min-h-screen bg-zinc-50 text-zinc-950">
      {/* Desktop sidebar */}
      <aside className="hidden w-64 shrink-0 border-r border-zinc-200 bg-white p-4 lg:sticky lg:top-0 lg:block lg:h-screen">
        {navBody}
      </aside>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="fixed inset-0 z-50 flex lg:hidden">
          <div
            className="fixed inset-0 bg-black/30"
            onClick={() => setMobileOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-10 flex w-72 max-w-full flex-col bg-white p-4 shadow-xl">
            <button
              type="button"
              onClick={() => setMobileOpen(false)}
              className="absolute right-3 top-3 rounded-md p-1.5 text-zinc-500 hover:bg-zinc-100"
              aria-label="Đóng menu"
            >
              <X className="h-5 w-5" />
            </button>
            {navBody}
          </aside>
        </div>
      )}

      {/* Main content */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center justify-between border-b border-zinc-200 bg-white/95 px-4 backdrop-blur lg:px-8">
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => setMobileOpen(true)}
              className="rounded-md border border-zinc-200 p-1.5 text-zinc-700 hover:bg-zinc-100 lg:hidden"
              aria-label="Mở menu"
            >
              <Menu className="h-4 w-4" />
            </button>
            <div className="flex items-center gap-2 text-xs text-zinc-500">
              <LayoutGrid className="h-3.5 w-3.5 text-zinc-400" />
              <span className="font-medium text-zinc-900">ToolNet ADS Search</span>
              <span className="hidden sm:inline text-zinc-400">/</span>
              <span className="hidden sm:inline">Kho dữ liệu nội bộ ưu tiên Local-first</span>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {authenticated && user ? (
              <Link
                href="/account"
                className="flex items-center gap-2 rounded-full border border-zinc-200 bg-zinc-50 px-3 py-1 text-xs font-medium text-zinc-800 hover:border-zinc-300 hover:bg-white"
              >
                <UserCircle2 className="h-3.5 w-3.5 text-zinc-600" />
                <span className="max-w-[140px] truncate">{user.full_name}</span>
              </Link>
            ) : (
              <div className="flex items-center gap-2">
                <Link
                  href="/login"
                  className="rounded-md border border-zinc-200 bg-white px-3 py-1.5 text-xs font-medium text-zinc-900 hover:bg-zinc-50"
                >
                  Đăng nhập
                </Link>
                <Link
                  href="/register"
                  className="rounded-md bg-zinc-950 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-800"
                >
                  Đăng ký
                </Link>
              </div>
            )}
          </div>
        </header>

        <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 lg:px-8">{children}</main>
      </div>
    </div>
  );
}

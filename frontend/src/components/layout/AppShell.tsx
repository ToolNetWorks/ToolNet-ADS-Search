"use client";

import React, { useState, useEffect } from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Bookmark,
  ChevronLeft,
  ChevronRight,
  Compass,
  CreditCard,
  Globe,
  History,
  LayoutDashboard,
  LogIn,
  LogOut,
  Menu,
  Package,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Settings,
  Sparkles,
  UserCircle2,
  X,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { cn } from "@/lib/cn";

const NAV_ITEMS = [
  { href: "/", label: "Tìm kiếm & Thư viện", icon: Search, badge: null },
  { href: "/winning-products", label: "Sản phẩm WIN", icon: Package, badge: null },
  { href: "/competitors", label: "Domain & Fanpage", icon: Globe, badge: null },
  { href: "/campaigns", label: "Lập kế hoạch chiến dịch", icon: LayoutDashboard, badge: null },
  { href: "/favorites", label: "Quảng cáo đã lưu", icon: Bookmark, badge: null },
  { href: "/history", label: "Lịch sử tìm kiếm", icon: History, badge: null },
  { href: "/account", label: "Tài khoản & Gói", icon: CreditCard, badge: null },
];

export function AppShell({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const sidebarRef = React.useRef<HTMLElement>(null);
  const menuTriggerRef = React.useRef<HTMLButtonElement>(null);
  const closeMenuRef = React.useRef<HTMLButtonElement>(null);
  const { authenticated, user, tenant, subscription, usage, logout } = useAuth();

  // Persist sidebar collapsed state (desktop only).
  useEffect(() => {
    try {
      const saved = localStorage.getItem("sidebarCollapsed");
      if (saved !== null) {
        setSidebarCollapsed(saved === "true");
      }
    } catch {
      // Storage can be unavailable in private/restricted contexts.
    }
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem("sidebarCollapsed", sidebarCollapsed.toString());
    } catch {
      // Storage can be unavailable in private/restricted contexts.
    }
  }, [sidebarCollapsed]);

  // Close the mobile drawer after navigation.
  useEffect(() => {
    setMobileMenuOpen(false);
    setAccountMenuOpen(false);
  }, [pathname]);

  useEffect(() => {
    if (!mobileMenuOpen) return;

    const body = document.body;
    const root = document.documentElement;
    const menuTrigger = menuTriggerRef.current;
    const scrollY = window.scrollY;
    const previous = {
      position: body.style.position,
      top: body.style.top,
      width: body.style.width,
      overflow: body.style.overflow,
      rootOverflow: root.style.overflow,
    };
    // Fixed body also locks background touch scrolling in iOS Safari.
    body.style.position = "fixed";
    body.style.top = `-${scrollY}px`;
    body.style.width = "100%";
    body.style.overflow = "hidden";
    root.style.overflow = "hidden";
    closeMenuRef.current?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = Array.from(sidebarRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled])',
      ) ?? []).filter((element) => element.getClientRects().length > 0);
      const first = focusable[0];
      const last = focusable.at(-1);
      if (!first || !last) return;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
        return;
      }
      if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    const handleResize = () => {
      if (window.innerWidth < 1024) return;
      setMobileMenuOpen(false);
    };
    document.addEventListener("keydown", handleKeyDown);
    window.addEventListener("resize", handleResize);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("resize", handleResize);
      Object.assign(body.style, {
        position: previous.position,
        top: previous.top,
        width: previous.width,
        overflow: previous.overflow,
      });
      root.style.overflow = previous.rootOverflow;
      window.scrollTo(0, scrollY);
      menuTrigger?.focus({ preventScroll: true });
    };
  }, [mobileMenuOpen]);

  const searchUsage = usage?.operations.find((op) => op.operation_kind === "search");
  const planName = subscription?.plan.display_name ?? (authenticated ? "Chưa kích hoạt gói" : "Chưa đăng nhập");
  const limit = searchUsage?.cycle_limit ?? searchUsage?.daily_limit;
  const used = searchUsage?.cycle_used ?? searchUsage?.used_today ?? 0;
  const usageRatio = limit ? used / limit : 0;
  const quotaColor =
    usageRatio >= 0.9
      ? "var(--color-error)"
      : usageRatio >= 0.7
      ? "var(--color-warning)"
      : "var(--color-success)";

  const isActive = (href: string) => {
    if (href === "/") return pathname === "/" || pathname.startsWith("/ads/");
    return pathname.startsWith(href);
  };

  return (
    <div className="flex min-h-dvh bg-[var(--bg-canvas)] text-[var(--text-primary)]">
      {/* Sidebar Overlay for Mobile */}
      {mobileMenuOpen && (
        <div
          className="fixed inset-0 z-[var(--z-overlay)] bg-black/30 lg:hidden"
          data-mobile-overlay
          onClick={() => setMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Sidebar */}
      <aside
        ref={sidebarRef}
        id="navigation-sidebar"
        className={cn(
          "fixed left-0 top-0 z-[var(--z-sidebar)] h-dvh max-w-[calc(100%-3rem)] border-r border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)]",
          "flex w-[var(--sidebar-width)] flex-col transition-transform duration-200 ease-out",
          "lg:visible lg:transition-[width] lg:translate-x-0",
          sidebarCollapsed ? "lg:w-[var(--sidebar-width-collapsed)]" : "lg:w-[var(--sidebar-width)]",
          mobileMenuOpen ? "visible translate-x-0 shadow-xl" : "invisible -translate-x-full",
        )}
        aria-label="Navigation sidebar"
        role={mobileMenuOpen ? "dialog" : undefined}
        aria-modal={mobileMenuOpen || undefined}
      >
        <div className="flex h-full flex-col">
          {/* Logo & Brand */}
          <div className="flex h-16 shrink-0 items-center justify-between border-b border-[var(--color-border-hairline)] px-4">
            <Link
              href="/"
              className="flex items-center gap-3"
              onClick={() => setMobileMenuOpen(false)}
              aria-label="ToolNet ADS Search - Trang chủ"
            >
              <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--color-primary)] text-[var(--color-primary-on)]">
                <Compass className="h-5 w-5" aria-hidden="true" />
              </div>
              <div className={cn("min-w-0", sidebarCollapsed && "lg:hidden")}>
                <div className="truncate text-sm font-semibold text-[var(--color-text-primary)]">
                  ToolNet ADS
                </div>
                <div className="truncate text-[11px] text-[var(--color-text-quaternary)]">
                  Intelligence Suite
                </div>
              </div>
            </Link>
            <div className="flex shrink-0 items-center gap-1">
              <button
                ref={closeMenuRef}
                type="button"
                onClick={() => setMobileMenuOpen(false)}
                className="flex h-11 w-11 items-center justify-center rounded-lg text-[var(--color-text-tertiary)] transition-colors hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] lg:hidden"
                aria-label="Đóng menu"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
              <button
                type="button"
                onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
                className="hidden h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--color-text-tertiary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] transition-colors lg:flex"
                aria-label={sidebarCollapsed ? "Mở rộng sidebar" : "Thu gọn sidebar"}
                aria-expanded={!sidebarCollapsed}
              >
                {sidebarCollapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
              </button>
            </div>
          </div>

          {/* Navigation */}
          <nav className="min-h-0 flex-1 overflow-y-auto overscroll-contain py-4 px-3" aria-label="Main navigation">
            <ul className="space-y-1" role="list">
              {NAV_ITEMS.map((item) => {
                if (item.href === "/campaigns" && pathname.startsWith("/ads/")) return null;
                const active = isActive(item.href);
                const Icon = item.icon;
                return (
                  <li key={item.href}>
                    <Link
                      href={item.href}
                      onClick={() => setMobileMenuOpen(false)}
                      className={cn(
                        "flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium transition-all duration-120",
                        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus)] focus-visible:ring-offset-2 focus-visible:ring-offset-[var(--color-bg-surface)]",
                        active
                          ? "bg-[var(--color-primary-subtle)] text-[var(--color-primary-text)]"
                          : "text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)]",
                        sidebarCollapsed && "lg:justify-center lg:px-2"
                      )}
                      aria-current={active ? "page" : undefined}
                      title={sidebarCollapsed ? item.label : undefined}
                    >
                      <Icon className="h-5 w-5 shrink-0" aria-hidden="true" />
                      <span className={cn("truncate", sidebarCollapsed && "lg:hidden")}>{item.label}</span>
                      {item.badge && (
                        <span className="ml-auto inline-flex h-5 min-w-5 items-center justify-center rounded-full px-1.5 text-[10px] font-medium bg-[var(--color-primary)] text-[var(--color-primary-on)]">
                          {item.badge}
                        </span>
                      )}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </nav>

          {/* Footer: Plan Info & Account */}
          <div className="shrink-0 border-t border-[var(--color-border-hairline)] p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
            {authenticated && (
              <div className={cn("space-y-3 mb-3", sidebarCollapsed && "lg:hidden")}>
                <div className="rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] p-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-[var(--color-text-tertiary)]">Gói hiện tại</span>
                    <span className="rounded border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--color-text-primary)]">
                      {planName}
                    </span>
                  </div>
                  {searchUsage && (
                    <div className="mt-2 space-y-1.5 text-xs text-[var(--color-text-secondary)] tabular-nums">
                      <div className="flex items-center justify-between">
                        <span>{searchUsage.cycle_limit != null ? "Lượt tìm trong chu kỳ" : "Lượt tìm hôm nay"}</span>
                        <span className="font-medium text-[var(--color-text-primary)]">
                          {used} / {limit ?? "Theo gói"}
                        </span>
                      </div>
                      {limit != null && limit > 0 && (
                        <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-neutral-200)]">
                          <div
                            className="h-full transition-[width] duration-200"
                            style={{ width: `${Math.min(100, Math.round(usageRatio * 100))}%`, backgroundColor: quotaColor }}
                          />
                        </div>
                      )}
                    </div>
                  )}
                  <Link
                    href="/account"
                    onClick={() => setMobileMenuOpen(false)}
                    className="mt-2.5 flex w-full items-center justify-center gap-1.5 rounded-md border border-[var(--color-primary)] bg-[var(--color-primary-subtle)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-primary-text)] hover:bg-[var(--color-brand-100)]"
                  >
                    <Sparkles className="h-3.5 w-3.5" aria-hidden="true" />
                    Nâng cấp & Quản lý hạn mức
                  </Link>
                </div>
              </div>
            )}

            <div className={cn(sidebarCollapsed && "lg:hidden")}>
              {authenticated && user ? (
                  <div className="flex items-center justify-between px-2">
                    <div className="min-w-0">
                      <div className="truncate text-xs font-semibold text-[var(--color-text-primary)]">
                        {user.full_name}
                      </div>
                      <div className="truncate text-[11px] text-[var(--color-text-quaternary)]">
                        {tenant?.name ?? user.email}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void logout(false)}
                      title="Đăng xuất"
                      className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg text-[var(--color-text-tertiary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] transition-colors"
                    >
                      <LogOut className="h-4 w-4" aria-hidden="true" />
                    </button>
                  </div>
                ) : (
                  <div className="space-y-2">
                    <Link
                      href="/login"
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex w-full items-center justify-center gap-2 rounded-lg border border-[var(--color-border-default)] bg-[var(--color-bg-surface)] px-3 py-2 text-xs font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-neutral-50)]"
                    >
                      <LogIn className="h-3.5 w-3.5" aria-hidden="true" />
                      Đăng nhập Workspace
                    </Link>
                    <Link
                      href="/register"
                      onClick={() => setMobileMenuOpen(false)}
                      className="flex w-full items-center justify-center gap-2 rounded-lg bg-[var(--color-primary)] px-3 py-2 text-xs font-medium text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]"
                    >
                      <UserCircle2 className="h-3.5 w-3.5" aria-hidden="true" />
                      Tạo tài khoản
                    </Link>
                  </div>
              )}
            </div>
            {sidebarCollapsed && (
              <div className="hidden flex-col items-center gap-2 lg:flex">
                {authenticated ? (
                  <button
                    type="button"
                    onClick={() => void logout(false)}
                    title="Đăng xuất"
                    className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--color-text-tertiary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] transition-colors"
                  >
                    <LogOut className="h-4 w-4" aria-hidden="true" />
                  </button>
                ) : (
                  <Link
                    href="/login"
                    onClick={() => setMobileMenuOpen(false)}
                    className="flex h-8 w-8 items-center justify-center rounded-lg text-[var(--color-text-tertiary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] transition-colors"
                  >
                    <LogIn className="h-4 w-4" aria-hidden="true" />
                  </Link>
                )}
              </div>
            )}
          </div>
        </div>
      </aside>

      {/* Main Content */}
      <div
        inert={mobileMenuOpen}
        className={cn(
          "flex min-w-0 flex-1 flex-col transition-[margin] duration-200 ease-out",
          sidebarCollapsed ? "lg:ml-[var(--sidebar-width-collapsed)]" : "lg:ml-[var(--sidebar-width)]",
        )}
      >
        {/* Header */}
        <header className="sticky top-0 z-[var(--z-sticky)] flex h-[var(--header-height)] shrink-0 items-center justify-between border-b border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-4 lg:px-8">
          <div className="flex items-center gap-3">
            <button
              ref={menuTriggerRef}
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="flex h-9 w-9 items-center justify-center rounded-lg text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] lg:hidden"
              aria-label="Mở menu"
              aria-expanded={mobileMenuOpen}
              aria-controls="navigation-sidebar"
            >
              <Menu className="h-5 w-5" aria-hidden="true" />
            </button>

            <button
              type="button"
              onClick={() => setSidebarCollapsed(!sidebarCollapsed)}
              className="hidden h-9 w-9 items-center justify-center rounded-lg text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)] lg:flex"
              aria-label={sidebarCollapsed ? "Mở rộng sidebar" : "Thu gọn sidebar"}
              aria-expanded={!sidebarCollapsed}
            >
              {sidebarCollapsed ? <PanelLeftOpen className="h-5 w-5" /> : <PanelLeftClose className="h-5 w-5" />}
            </button>

            {!sidebarCollapsed && (
              <div className="hidden items-center gap-2 px-2 lg:flex">
                <span className="font-medium text-[var(--color-text-primary)]">ToolNet ADS Search</span>
              </div>
            )}
          </div>

          <div className="flex items-center gap-2">
            {authenticated && user ? (
              <div className="relative">
                <button
                  type="button"
                  id="account-menu-trigger"
                  data-account-menu-trigger
                  onClick={() => setAccountMenuOpen(!accountMenuOpen)}
                  className="flex items-center gap-2 rounded-full border border-[var(--color-border-hairline)] bg-[var(--color-neutral-50)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] transition-colors hover:border-[var(--color-border-default)] hover:bg-[var(--color-bg-surface)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-focus)]"
                  aria-haspopup="true"
                  aria-expanded={accountMenuOpen}
                  aria-controls="account-menu"
                >
                  <UserCircle2 className="h-4 w-4 text-[var(--color-text-tertiary)]" aria-hidden="true" />
                  <span className="max-w-[140px] truncate">{user.full_name}</span>
                  <svg className="h-3.5 w-3.5 text-[var(--color-text-quaternary)]" fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                    <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 9l-7 7-7-7" />
                  </svg>
                </button>
                {accountMenuOpen && (
                  <AccountMenu
                    user={user}
                    tenant={tenant}
                    onLogout={() => void logout(false)}
                    onClose={() => setAccountMenuOpen(false)}
                  />
                )}
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <Link
                  href="/login"
                  className="rounded-md border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-neutral-50)]"
                >
                  Đăng nhập
                </Link>
                <Link
                  href="/register"
                  className="rounded-md bg-[var(--color-primary)] px-3 py-1.5 text-xs font-medium text-[var(--color-primary-on)] hover:bg-[var(--color-primary-hover)]"
                >
                  Đăng ký
                </Link>
              </div>
            )}
          </div>
        </header>

        {/* Main */}
        <main className="mx-auto min-w-0 w-full max-w-[var(--container-max)] flex-1 px-4 py-6 lg:px-8">
          {children}
        </main>
      </div>
    </div>
  );
}

function AccountMenu({
  user,
  tenant,
  onLogout,
  onClose,
}: {
  user: { full_name: string; email: string };
  tenant: { name: string } | null;
  onLogout: () => void;
  onClose: () => void;
}) {
  const contentRef = React.useRef<HTMLDivElement>(null);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      const target = event.target as Element | null;
      if (contentRef.current?.contains(target)) return;
      if (target?.closest("[data-account-menu-trigger]")) return;
      onClose();
    };
    const handleEscape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };

    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleEscape);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleEscape);
    };
  }, [onClose]);

  return (
    <div
      ref={contentRef}
      id="account-menu"
      className="absolute right-0 top-[calc(100%+8px)] z-[var(--z-dropdown)] w-56 rounded-lg border border-[var(--color-border-hairline)] bg-[var(--color-bg-surface)] shadow-[var(--shadow-lg)] animate-slide-in-from-top"
      role="menu"
    >
      <div className="border-b border-[var(--color-border-hairline)] px-3 py-2">
        <p className="truncate text-sm font-medium text-[var(--color-text-primary)]">{user.full_name}</p>
        <p className="truncate text-xs text-[var(--color-text-tertiary)]">{tenant?.name ?? user.email}</p>
      </div>
      <nav className="py-1" aria-label="Account menu">
        <Link
          href="/account"
          onClick={onClose}
          className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)]"
        >
          <Settings className="h-4 w-4" aria-hidden="true" />
          Tài khoản & Gói
        </Link>
        <button
          type="button"
          onClick={() => {
            onLogout();
            onClose();
          }}
          className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium text-[var(--color-text-secondary)] hover:bg-[var(--color-neutral-100)] hover:text-[var(--color-text-primary)]"
        >
          <LogOut className="h-4 w-4" aria-hidden="true" />
          Đăng xuất
        </button>
      </nav>
    </div>
  );
}

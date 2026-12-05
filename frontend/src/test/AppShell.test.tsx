import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { AppShell } from "@/components/layout/AppShell";
import * as AuthContext from "@/context/AuthContext";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
}));

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

describe("AppShell navigation regressions", () => {
  beforeEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    vi.spyOn(AuthContext, "useAuth").mockReturnValue({
      loading: false,
      authenticated: true,
      user: {
        user_id: "u1",
        tenant_id: "t1",
        email: "demo@example.com",
        full_name: "Demo",
        role: "customer",
        status: "active",
        last_login_at: null,
        created_at: "2026-12-02T00:00:00Z",
      },
      tenant: {
        tenant_id: "t1",
        name: "Demo Workspace",
        slug: "demo",
        status: "active",
        created_at: "2026-12-02T00:00:00Z",
      },
      subscription: null,
      usage: null,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshWorkspace: vi.fn(),
    });
  });

  it("opens and closes the mobile drawer with the header menu button", () => {
    render(<AppShell><div>Nội dung</div></AppShell>);

    const aside = screen.getByLabelText("Navigation sidebar");
    expect(aside.className).toContain("-translate-x-full");

    fireEvent.click(screen.getByRole("button", { name: "Mở menu" }));

    expect(screen.getByRole("button", { name: "Đóng menu" })).toBeInTheDocument();
    expect(aside.className).toContain("translate-x-0");
    expect(aside.className).not.toContain("-translate-x-full");
    expect(document.querySelector(".fixed.inset-0.bg-black\\/30")).not.toBeNull();
    expect(document.body.style.position).toBe("fixed");
    expect(document.documentElement.style.overflow).toBe("hidden");

    fireEvent.click(screen.getByRole("button", { name: "Đóng menu" }));

    expect(screen.getByRole("button", { name: "Mở menu" })).toHaveAttribute("aria-expanded", "false");
    expect(aside.className).toContain("-translate-x-full");
    expect(document.body.style.position).toBe("");
    expect(document.documentElement.style.overflow).toBe("");
  });

  it("closes on Escape and restores background scrolling and menu focus", () => {
    render(<AppShell><div>Nội dung</div></AppShell>);
    const trigger = screen.getByRole("button", { name: "Mở menu" });
    fireEvent.click(trigger);
    expect(screen.getByRole("dialog")).toHaveAttribute("aria-modal", "true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.body.style.overflow).toBe("");
    expect(trigger).toHaveFocus();
  });

  it("keeps desktop collapse reversible and moves the content margin", () => {
    render(<AppShell><div>Nội dung</div></AppShell>);

    const content = screen.getByText("Nội dung").parentElement?.parentElement;
    expect(content?.className).toContain("lg:ml-[var(--sidebar-width)]");

    const collapseButtons = screen.getAllByRole("button", { name: "Thu gọn sidebar" });
    expect(collapseButtons.length).toBeGreaterThan(0);
    fireEvent.click(collapseButtons[0]);

    expect(screen.getAllByRole("button", { name: "Mở rộng sidebar" }).length).toBeGreaterThan(0);
    expect(content?.className).toContain("lg:ml-[var(--sidebar-width-collapsed)]");
  });

  it("opens the desktop account menu from the visible user trigger", () => {
    render(<AppShell><div>Nội dung</div></AppShell>);

    const trigger = screen.getByRole("button", { name: /Demo/ });
    expect(trigger).toHaveAttribute("aria-expanded", "false");

    fireEvent.click(trigger);

    expect(trigger).toHaveAttribute("aria-expanded", "true");
    const menu = screen.getByRole("menu");
    expect(within(menu).getByRole("link", { name: /Tài khoản & Gói/ })).toBeInTheDocument();
  });
});

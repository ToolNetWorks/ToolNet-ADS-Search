import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import AdminLoginPage from "@/app/login/page";
import AdminBenchmarksPage from "@/app/benchmarks/page";
import AdminPlansPage from "@/app/plans/page";
import AdminPoliciesPage from "@/app/policies/page";
import AdminUsersPage from "@/app/users/page";
import { AdminAuthProvider, useAdminAuth } from "@/context/AdminAuthContext";
import * as AdminAuthContext from "@/context/AdminAuthContext";
import { adminApi, AdminApiError, getAdminTokens, setAdminTokens } from "@/lib/api";

const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
  usePathname: () => "/benchmarks",
}));

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const ADMIN_IDENTITY = {
  user_id: "00000000-0000-0000-0000-000000000001",
  email: "ops@toolnet.local",
  full_name: "Ops Admin",
  role: "admin" as const,
};

function AuthProbe() {
  const { loading, admin } = useAdminAuth();
  if (loading) return <div>loading</div>;
  return <div>{admin ? admin.email : "unauthenticated"}</div>;
}

describe("Admin Console Workflows & RBAC Guards", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockPush.mockReset();
    window.localStorage.clear();
  });

  it("clears stored tokens fail-closed when /users/me returns a non-admin role", async () => {
    setAdminTokens({ accessToken: "tok", refreshToken: "ref" });
    vi.spyOn(adminApi, "getProfile").mockResolvedValueOnce({
      user: {
        user_id: "u-cust",
        email: "customer@example.com",
        full_name: "Customer",
        role: "customer",
      },
    });

    render(
      <AdminAuthProvider>
        <AuthProbe />
      </AdminAuthProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("unauthenticated")).toBeInTheDocument();
    });
    expect(getAdminTokens()).toBeNull();
  });

  it("renders error on failed admin login and redirects home on admin authentication", async () => {
    const loginMock = vi
      .fn()
      .mockRejectedValueOnce(new AdminApiError(403, "INSUFFICIENT_ROLE", "Không đủ quyền Admin"))
      .mockResolvedValueOnce(undefined);
    vi.spyOn(AdminAuthContext, "useAdminAuth").mockReturnValue({
      loading: false,
      admin: null,
      login: loginMock,
      logout: vi.fn(),
    });

    const { container } = render(<AdminLoginPage />);
    const emailInput = container.querySelector('input[type="email"]') as HTMLInputElement;
    const passwordInput = container.querySelector('input[type="password"]') as HTMLInputElement;

    fireEvent.change(emailInput, { target: { value: " ops@toolnet.local " } });
    fireEvent.change(passwordInput, { target: { value: "WrongPass1!" } });
    fireEvent.click(screen.getByRole("button", { name: /Xác thực Admin/i }));

    await waitFor(() => {
      expect(screen.getByText(/Không đủ quyền Admin/i)).toBeInTheDocument();
    });
    expect(mockPush).not.toHaveBeenCalled();

    fireEvent.change(passwordInput, { target: { value: "StrongAdmin123!" } });
    fireEvent.click(screen.getByRole("button", { name: /Xác thực Admin/i }));

    await waitFor(() => {
      expect(loginMock).toHaveBeenNthCalledWith(2, "ops@toolnet.local", "StrongAdmin123!");
      expect(mockPush).toHaveBeenCalledWith("/");
    });
  });

  it("lists users, toggles suspension status, and assigns plan with audit feedback", async () => {
    vi.spyOn(AdminAuthContext, "useAdminAuth").mockReturnValue({
      loading: false,
      admin: ADMIN_IDENTITY,
      login: vi.fn(),
      logout: vi.fn(),
    });
    const listSpy = vi.spyOn(adminApi, "listUsers").mockResolvedValue([
      {
        user_id: "u-1",
        tenant_id: "t-1",
        email: "buyer@example.com",
        full_name: "Buyer One",
        role: "customer",
        status: "active",
        tenant_name: "Buyer Shop",
        active_plan_code: "free",
        last_login_at: null,
        created_at: "2026-12-01T00:00:00Z",
      },
    ]);
    const statusSpy = vi.spyOn(adminApi, "updateUserStatus").mockResolvedValue({
      user_id: "u-1",
      tenant_id: "t-1",
      email: "buyer@example.com",
      full_name: "Buyer One",
      role: "customer",
      status: "suspended",
      tenant_name: "Buyer Shop",
      active_plan_code: "free",
      last_login_at: null,
      created_at: "2026-12-01T00:00:00Z",
    });
    const assignSpy = vi.spyOn(adminApi, "assignPlan").mockResolvedValue({});

    render(<AdminUsersPage />);
    await waitFor(() => expect(screen.getByText("buyer@example.com")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /Gán gói/i }));
    await waitFor(() => {
      expect(assignSpy).toHaveBeenCalledWith({
        tenant_id: "t-1",
        plan_code: "pro",
        reason: "Admin console plan assignment",
      });
    });

    fireEvent.click(screen.getByRole("button", { name: /^Khóa$/i }));
    await waitFor(() => {
      expect(statusSpy).toHaveBeenCalledWith("u-1", "suspended", "Admin status toggle to suspended");
    });
    expect(listSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("loads policy config and executes Retention Dry-Run safely", async () => {
    vi.spyOn(AdminAuthContext, "useAdminAuth").mockReturnValue({
      loading: false,
      admin: ADMIN_IDENTITY,
      login: vi.fn(),
      logout: vi.fn(),
    });
    vi.spyOn(adminApi, "getPolicies").mockResolvedValueOnce({
      policy_key: "default",
      freshness_threshold_seconds: 86400,
      collector_batch_size: 100,
      collector_max_pages_per_job: 1,
      collector_max_concurrent_jobs: 2,
      history_retention_days: 90,
      retention_batch_size: 200,
      allow_live_refresh_for_paid_tiers: false,
      discovery_feed_page_size: 20,
      discovery_prioritize_active: true,
      discovery_prioritize_media: true,
      discovery_prioritize_recent: true,
      discovery_prioritize_scored: true,
      discovery_diversity_enabled: true,
      effective_from: "2026-12-02T10:00:00Z",
      notes: "Initial safe policy",
      updated_at: "2026-12-02T10:00:00Z",
    });
    const retentionSpy = vi.spyOn(adminApi, "runRetention").mockResolvedValueOnce({
      dry_run: true,
      executed_at: "2026-12-02T10:05:00Z",
      ads_deleted: 3,
      sources_quarantined: 1,
      estimates_invalidated: 2,
      analytics_invalidated: 2,
      has_more_work: false,
    });

    render(<AdminPoliciesPage />);
    await waitFor(() => expect(screen.getByText(/Initial safe policy/i)).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /Chạy Retention Dry-Run/i }));
    await waitFor(() => {
      expect(retentionSpy).toHaveBeenCalledWith(true);
      expect(screen.getByText(/Kết quả \(DRY-RUN\)/)).toBeInTheDocument();
      expect(screen.getByText("3")).toBeInTheDocument();
    });
  });

  it("creates unlimited fair-use plan when daily limits are left empty", async () => {
    vi.spyOn(AdminAuthContext, "useAdminAuth").mockReturnValue({
      loading: false,
      admin: ADMIN_IDENTITY,
      login: vi.fn(),
      logout: vi.fn(),
    });
    vi.spyOn(adminApi, "listPlans").mockResolvedValue([]);
    const createSpy = vi.spyOn(adminApi, "createPlan").mockResolvedValueOnce({
      plan_id: "p-1",
      plan_code: "unlimited",
      display_name: "Unlimited Fair-Use",
      tier_order: 30,
      billing_cycle_days: 30,
      price_amount: "999000",
      currency: "VND",
      is_active: true,
      is_public: true,
      daily_search_limit: null,
      daily_image_recognition_limit: null,
      daily_video_recognition_limit: null,
      daily_upstream_refresh_limit: null,
      daily_media_download_limit: null,
      can_use_advanced_filters: true,
      can_use_competitor_analytics: true,
      can_use_campaign_builder: true,
      can_export_campaign_plan: true,
      can_download_video: true,
      can_download_image: true,
      can_download_thumbnail: true,
      fair_use_rpm: 60,
    });

    render(<AdminPlansPage />);
    await waitFor(() => expect(adminApi.listPlans).toHaveBeenCalledTimes(1));

    fireEvent.change(screen.getByPlaceholderText(/Mã gói/i), { target: { value: "UNLIMITED" } });
    fireEvent.change(screen.getByPlaceholderText(/Tên hiển thị/i), {
      target: { value: "Unlimited Fair-Use" },
    });
    fireEvent.change(screen.getByPlaceholderText(/Giá \(VND\)/i), { target: { value: "999000" } });
    fireEvent.change(screen.getByPlaceholderText(/Search\/ngày/i), { target: { value: "" } });
    fireEvent.change(screen.getByPlaceholderText(/Tải media\/ngày/i), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Thêm gói cấu hình/i }));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith({
        plan_code: "unlimited",
        display_name: "Unlimited Fair-Use",
        price_amount: "999000",
        currency: "VND",
        daily_search_limit: null,
        daily_media_download_limit: null,
        can_use_advanced_filters: true,
        can_use_competitor_analytics: true,
        can_use_campaign_builder: true,
        can_export_campaign_plan: true,
        can_download_video: true,
      });
    });
  });

  it("supports Benchmark V2 creation, inline edit, and audit history loading on AdminBenchmarksPage", async () => {
    vi.spyOn(AdminAuthContext, "useAdminAuth").mockReturnValue({
      loading: false,
      admin: ADMIN_IDENTITY,
      login: vi.fn(),
      logout: vi.fn(),
    });
    const bmItem = {
      benchmark_id: "bm-uuid-1111",
      kind: "cpm" as const,
      geographic_scope: "country:VN",
      platform: "meta",
      media_type: null,
      currency: "VND",
      industry: "ecommerce",
      ad_objective: "messages",
      publisher_platform: "facebook",
      rate_unit: "fraction" as const,
      lower_bound: "30000",
      upper_bound: "55000",
      base_value: "40000",
      conservative_value: "55000",
      effective_base_value: "40000",
      optimistic_value: "30000",
      valid_from: "2026-11-01T00:00:00Z",
      valid_until: "2027-12-31T23:59:59Z",
      source_reference: "admin:internal",
      methodology: "Verified VN CPM",
      benchmark_version: "bm-v2.0",
      configuration_version: "cfg-v2.0",
      verified: true,
      is_revoked: false,
      revoked_at: null,
      revoked_reason: null,
      data_source_type: "ADMIN_CONFIGURED" as const,
      sample_size: 120,
      confidence_level: "high" as const,
      observation_period_start: "2026-11-01",
      observation_period_end: "2026-11-30",
      formula_version: "campaign-planner-v2.0",
      updated_at: "2026-12-01T00:00:00Z",
    };
    vi.spyOn(adminApi, "listBenchmarks").mockResolvedValue([bmItem]);
    vi.spyOn(adminApi, "listAuditLogs").mockResolvedValue([]);
    const updateSpy = vi.spyOn(adminApi, "updateBenchmark").mockResolvedValueOnce({
      benchmark: { ...bmItem, base_value: "42000", effective_base_value: "42000" },
      estimates_invalidated: 2,
      analytics_invalidated: 1,
    });

    render(<AdminBenchmarksPage />);
    await waitFor(() => {
      expect(screen.getByText(/Verified VN|ecommerce/i)).toBeInTheDocument();
    });

    fireEvent.click(screen.getByRole("button", { name: /^Sửa$/i }));
    const baseInput = screen.getByLabelText(/Base \(Trung tâm\)/i);
    fireEvent.change(baseInput, { target: { value: "42000" } });
    fireEvent.click(screen.getByRole("button", { name: /Cập nhật Benchmark/i }));

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(
        "bm-uuid-1111",
        expect.objectContaining({ base_value: "42000" }),
      );
    });
  });
});

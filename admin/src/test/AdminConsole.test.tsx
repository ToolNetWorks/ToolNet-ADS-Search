import React from "react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import { AdminOverviewPanel } from "@/components/AdminOverviewPanel";

const mockAuth = {
  loading: false,
  admin: null as { user_id: string; email: string; full_name: string; role: "admin" } | null,
  login: vi.fn(),
  logout: vi.fn(),
};

vi.mock("@/context/AdminAuthContext", () => ({
  useAdminAuth: () => mockAuth,
}));

const mockGetOverview = vi.fn();
const mockListCollectorJobs = vi.fn();

vi.mock("@/lib/api", () => ({
  adminApi: {
    getOverview: () => mockGetOverview(),
    listCollectorJobs: () => mockListCollectorJobs(),
  },
  AdminApiError: class extends Error {
    readonly status: number;
    readonly code: string;
    constructor(status: number, code: string, message: string) {
      super(message);
      this.status = status;
      this.code = code;
    }
  },
}));

describe("AdminOverviewPanel", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockAuth.loading = false;
    mockAuth.admin = null;
  });

  it("blocks unauthenticated or non-admin users fail-closed", () => {
    render(<AdminOverviewPanel />);
    expect(screen.getByText(/Yêu cầu xác thực Quản trị viên/i)).toBeInTheDocument();
    expect(mockGetOverview).not.toHaveBeenCalled();
  });

  it("separates customer usage, real upstream/AI counts, and media download grants vs client completions", async () => {
    mockAuth.admin = {
      user_id: "00000000-0000-0000-0000-000000000001",
      email: "admin@toolnet.local",
      full_name: "Ops Admin",
      role: "admin",
    };
    mockGetOverview.mockResolvedValueOnce({
      generated_at: "2026-12-02T12:00:00Z",
      total_users: 12,
      total_tenants: 9,
      active_subscriptions: 7,
      paid_revenue_total: "1990000",
      customer_operations_today: {
        search: 45,
        media_download: 6,
      },
      upstream_requests_today: 3,
      ai_requests_today: 2,
      media_download_stats: {
        authorized_requests_granted: 6,
        reported_client_completions: 4,
        rejected_before_authorization: 1,
        by_delivery_method: { direct_cdn_redirect: 6 },
        by_asset_kind: { video: 4, image: 2 },
        by_provider: { meta_official: 6 },
        by_reason_code: { quota_exceeded: 1 },
        counts_note:
          "authorized_requests_granted reflects backend download authorizations and redirects, not guaranteed client CDN completion.",
      },
      quota_separation_note:
        "Customer subscription usage is tracked independently from real upstream gateway requests.",
    });
    mockListCollectorJobs.mockResolvedValueOnce([]);

    render(<AdminOverviewPanel />);

    await waitFor(() => {
      expect(screen.getByText("12 / 9")).toBeInTheDocument();
    });
    expect(screen.getByText("3 / 2")).toBeInTheDocument();
    expect(screen.getByText("45")).toBeInTheDocument();
    expect(screen.getByText(/Cấp quyền \/ Redirect/i)).toBeInTheDocument();
    expect(screen.getByText(/Client hoàn thành/i)).toBeInTheDocument();
    expect(screen.getByText(/Từ chối trước cấp quyền/i)).toBeInTheDocument();
    expect(screen.getByText("4")).toBeInTheDocument();
    expect(screen.getByText("1")).toBeInTheDocument();
    expect(
      screen.getByText(/authorized_requests_granted reflects backend download authorizations/i),
    ).toBeInTheDocument();
  });
});

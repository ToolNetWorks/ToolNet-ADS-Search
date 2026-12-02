import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import {
  appendRecentlySeenIds,
  MAX_RECENTLY_SEEN_IDS,
  mergeUniqueAds,
  readRecentlySeenIds,
} from "@/lib/discoveryFeedState";
import { SearchWorkspace } from "@/components/search/SearchWorkspace";
import * as AuthContext from "@/context/AuthContext";
import { customerApi } from "@/lib/api";
import type { LocalSearchAd } from "@/types/api";

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const AUTH_STATE = {
  loading: false,
  authenticated: true,
  user: {
    user_id: "u1",
    tenant_id: "t1",
    email: "buyer@example.com",
    full_name: "Buyer",
    role: "customer" as const,
    status: "active" as const,
    last_login_at: null,
    created_at: "2026-12-02T00:00:00Z",
  },
  tenant: null,
  subscription: null,
  usage: null,
  login: vi.fn(),
  register: vi.fn(),
  logout: vi.fn(),
  refreshWorkspace: vi.fn(),
};

const EMPTY_METRIC = {
  value: null,
  lower_bound: null,
  upper_bound: null,
  scenarios: null,
  status: "INSUFFICIENT_DATA" as const,
  classification: null,
  reason_codes: [],
  unit: "currency",
  currency: null,
  evidence_references: [],
  methodology: null,
  expires_at: null,
};

function stubAd(libraryId: string, pageName: string): LocalSearchAd {
  return {
    advertisement_id: `00000000-0000-0000-0000-${libraryId.padStart(12, "0")}`,
    provider: "toolzerhub",
    platform: "meta",
    library_id: libraryId,
    page_name: pageName,
    title: `Sản phẩm ${libraryId}`,
    body: `Mô tả ${libraryId}`,
    status: "active",
    publisher_platforms: ["facebook"],
    media: [],
    analytics: {
      contract_version: "ads-intelligence-v1.0",
      estimated_metrics: {
        estimated_total_spend: EMPTY_METRIC,
        estimated_daily_spend: EMPTY_METRIC,
        estimated_impressions: EMPTY_METRIC,
        estimated_reach: EMPTY_METRIC,
        estimated_frequency: EMPTY_METRIC,
      },
      cost_metrics: {
        estimated_cpm: EMPTY_METRIC,
        estimated_cost_per_reach: EMPTY_METRIC,
        estimated_cost_per_1000_reach: EMPTY_METRIC,
        estimated_cpc: EMPTY_METRIC,
        estimated_cost_per_conversation: EMPTY_METRIC,
      },
      performance_metrics: {
        estimated_ctr: EMPTY_METRIC,
        estimated_clicks: EMPTY_METRIC,
        estimated_conversations: EMPTY_METRIC,
        estimated_conversation_rate: EMPTY_METRIC,
      },
      budget_projection: {
        projected_budget: EMPTY_METRIC,
        disclaimer: "Sim",
      },
      burst_index: EMPTY_METRIC,
      scaling_score: EMPTY_METRIC,
      duplicate_statistics: {
        duplicate_count: 0,
        similar_creative_count: 0,
        classification: null,
        status: "INSUFFICIENT_DATA",
        scope_note: "Local",
      },
      data_quality: "INSUFFICIENT_DATA",
      evidence: [],
      calculation_methodology: [],
      limitations: [],
    },
    verified_domains: [],
    first_seen_at: "2026-12-02T00:00:00Z",
    last_seen_at: "2026-12-03T00:00:00Z",
    providers: ["toolzerhub"],
    creative_media_types: [],
    ready_to_scale_eligible: false,
    weekly_breakout_eligible: false,
  };
}

describe("Shared ADS Discovery Feed Engine UI", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    window.localStorage.clear();
  });

  it("caps recently_seen IDs deterministically and deduplicates merged pages", () => {
    const oversized = Array.from({ length: MAX_RECENTLY_SEEN_IDS + 25 }, (_, i) => `ad-${i}`);
    const bounded = appendRecentlySeenIds([], oversized);
    expect(bounded).toHaveLength(MAX_RECENTLY_SEEN_IDS);
    expect(bounded[0]).toBe("ad-25");
    expect(readRecentlySeenIds()).toHaveLength(MAX_RECENTLY_SEEN_IDS);

    const a1 = stubAd("101", "Page A");
    const a2 = stubAd("102", "Page B");
    const merged = mergeUniqueAds([a1], [a1, a2]);
    expect(merged.map((x) => x.library_id)).toEqual(["101", "102"]);
  });

  it("loads Discovery Feed by default, rotates seed + records recently_seen on Refresh, and switches cleanly between Search & Discovery", async () => {
    vi.spyOn(AuthContext, "useAuth").mockReturnValue(AUTH_STATE);
    const feedSpy = vi
      .spyOn(customerApi, "getDiscoveryFeed")
      .mockResolvedValueOnce({
        tab: "all",
        seed: "seed-page-1",
        items: [stubAd("1001", "Page One"), stubAd("1002", "Page Two")],
        returned_count: 2,
        page_size: 20,
        has_more: true,
        next_cursor: "feed.v1.page2",
        data_source: "local",
        upstream_attempted: false,
        upstream_status: "not_attempted",
        freshness_status: "fresh",
        coverage_status: "partial_observed",
        last_observed_at: "2026-12-03T00:00:00Z",
        excluded_count: 0,
        diversity_enabled: true,
        disclaimer: "Khám phá ngẫu nhiên thông minh từ kho quảng cáo công khai dùng chung.",
      })
      .mockResolvedValueOnce({
        tab: "all",
        seed: "seed-page-1",
        items: [stubAd("1002", "Page Two"), stubAd("1003", "Page Three")],
        returned_count: 2,
        page_size: 20,
        has_more: false,
        next_cursor: null,
        data_source: "local",
        upstream_attempted: false,
        upstream_status: "not_attempted",
        freshness_status: "fresh",
        coverage_status: "partial_observed",
        last_observed_at: "2026-12-03T00:00:00Z",
        excluded_count: 0,
        diversity_enabled: true,
        disclaimer: "Khám phá ngẫu nhiên thông minh từ kho quảng cáo công khai dùng chung.",
      })
      .mockResolvedValueOnce({
        tab: "all",
        seed: "seed-refresh-2",
        items: [stubAd("1004", "Page Four")],
        returned_count: 1,
        page_size: 20,
        has_more: false,
        next_cursor: null,
        data_source: "local",
        upstream_attempted: false,
        upstream_status: "not_attempted",
        freshness_status: "fresh",
        coverage_status: "partial_observed",
        last_observed_at: "2026-12-03T00:00:00Z",
        excluded_count: 3,
        diversity_enabled: true,
        disclaimer: "Khám phá ngẫu nhiên thông minh từ kho quảng cáo công khai dùng chung.",
      });

    const searchSpy = vi.spyOn(customerApi, "searchAds").mockResolvedValue({
      items: [stubAd("2001", "Search Page")],
      returned_count: 1,
      has_more: false,
      next_cursor: null,
      search_mode: "auto",
      data_source: "gateway",
      freshness_status: "fresh",
      coverage_status: "partial_observed",
      last_observed_at: "2026-12-03T00:00:00Z",
      freshness: { status: "fresh", note: "OK", last_observed_at: "2026-12-03T00:00:00Z" },
      coverage: { status: "partial_observed", scope_description: "KW", disclaimer: "KW" },
    });
    vi.spyOn(customerApi, "recordHistory").mockResolvedValue({});

    render(<SearchWorkspace />);

    await waitFor(() => expect(screen.getByText("Page One")).toBeInTheDocument());
    expect(screen.getByText("Page Two")).toBeInTheDocument();

    // Load more via fallback button preserves session seed & deduplicates repeated items
    fireEvent.click(screen.getByRole("button", { name: /Tải thêm quảng cáo/i }));
    await waitFor(() => expect(screen.getByText("Page Three")).toBeInTheDocument());
    expect(feedSpy.mock.calls[1][0].seed).toBe("seed-page-1");
    expect(feedSpy.mock.calls[1][0].cursor).toBe("feed.v1.page2");

    // Click Refresh ("Làm mới quảng cáo") rotates seed and pushes 1001,1002,1003 into exclude_library_ids
    fireEvent.click(screen.getByRole("button", { name: /Làm mới quảng cáo/i }));
    await waitFor(() => expect(screen.getByText("Page Four")).toBeInTheDocument());
    expect(feedSpy.mock.calls[2][0].seed).not.toBe("seed-page-1");
    expect(feedSpy.mock.calls[2][0].exclude_library_ids).toEqual(["1001", "1002", "1003"]);

    // Submit keyword switches cleanly to searchAds mode without mixing discovery items
    fireEvent.change(screen.getByPlaceholderText(/Nhập từ khóa sản phẩm/i), {
      target: { value: "Thịt trâu" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Tìm kiếm$/i }));
    await waitFor(() => expect(searchSpy).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByText("Search Page")).toBeInTheDocument());
    expect(screen.queryByText("Page Four")).toBeNull();
  });
});

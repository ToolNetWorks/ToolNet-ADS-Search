import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { PlannerWorkspace } from "@/components/campaigns/PlannerWorkspace";
import * as AuthContext from "@/context/AuthContext";
import { customerApi } from "@/lib/api";
import { calculateInstantPlanner } from "@/lib/plannerMath";

const mockSearchParams = new URLSearchParams();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  useSearchParams: () => mockSearchParams,
}));

const AUTHENTICATED_CTX = {
  loading: false,
  authenticated: true,
  user: {
    user_id: "u1",
    tenant_id: "t1",
    email: "planner@example.com",
    full_name: "Planner User",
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

describe("Campaign Budget Planner V2", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockSearchParams.forEach((_, k) => mockSearchParams.delete(k));
  });

  it("computes exact VND Goal-Based 200 conversations and reverse Budget-Based 1,500,000 VND without float drift", () => {
    const goal = calculateInstantPlanner({
      mode: "results_to_budget",
      targetMetric: "conversations",
      budgetInputType: "total",
      targetResults: "200",
      totalBudget: "",
      dailyBudget: "",
      days: "10",
      currency: "VND",
      cpm: { conservative: "40000", base: "40000", optimistic: "40000" },
      frequency: { conservative: "1.5", base: "1.5", optimistic: "1.5" },
      ctr: { conservative: "", base: "", optimistic: "" },
      cvr: { conservative: "0.008", base: "0.008", optimistic: "0.008" },
    });
    expect(goal.status).toBe("PARTIAL");
    expect(goal.missingFields).toEqual(["ctr"]);
    expect(goal.base.reach).toBe("25000");
    expect(goal.base.impressions).toBe("37500");
    expect(goal.base.totalBudget).toBe("1500000");
    expect(goal.base.dailyBudget).toBe("150000");
    expect(goal.base.costPerConversation).toBe("7500");
    expect(goal.base.clicks).toBeNull();

    const reverse = calculateInstantPlanner({
      mode: "budget_to_results",
      targetMetric: "conversations",
      budgetInputType: "total",
      targetResults: "",
      totalBudget: "1500000",
      dailyBudget: "",
      days: "10",
      currency: "VND",
      cpm: { conservative: "40000", base: "40000", optimistic: "40000" },
      frequency: { conservative: "1.5", base: "1.5", optimistic: "1.5" },
      ctr: { conservative: "", base: "", optimistic: "" },
      cvr: { conservative: "0.008", base: "0.008", optimistic: "0.008" },
    });
    expect(reverse.base.impressions).toBe("37500");
    expect(reverse.base.reach).toBe("25000");
    expect(reverse.base.conversations).toBe("200");
    expect(reverse.base.costPerConversation).toBe("7500");

    const missing = calculateInstantPlanner({
      mode: "results_to_budget",
      targetMetric: "conversations",
      budgetInputType: "total",
      targetResults: "200",
      totalBudget: "",
      dailyBudget: "",
      days: "10",
      currency: "VND",
      cpm: { conservative: "", base: "", optimistic: "" },
      frequency: { conservative: "", base: "", optimistic: "" },
      ctr: { conservative: "", base: "", optimistic: "" },
      cvr: { conservative: "", base: "", optimistic: "" },
    });
    expect(missing.status).toBe("INSUFFICIENT_DATA");
    expect(missing.missingFields).toEqual(["cpm", "frequency", "cvr", "ctr"]);
  });

  it("updates Planner V2 UI instantly on input change without calling AI or search gateway and prefills ADS Detail handoff", async () => {
    vi.spyOn(AuthContext, "useAuth").mockReturnValue(AUTHENTICATED_CTX);
    vi.spyOn(customerApi, "listCampaignDrafts").mockResolvedValue([]);
    mockSearchParams.set("libraryId", "lib-vn-001");
    mockSearchParams.set("platform", "meta");

    vi.spyOn(customerApi, "getAdDetail").mockResolvedValue({
      provider: "meta_official",
      platform: "meta",
      library_id: "lib-vn-001",
      page_name: "Shop Mỹ Phẩm Hà Nội",
      title: "Serum B5 Phục Hồi",
      body: "Dưỡng ẩm chuyên sâu",
      cta_text: "Nhắn tin ngay",
      landing_url: "https://shopmypham.vn/serum-b5",
      status: "active",
      publisher_platforms: ["facebook", "instagram"],
      media: [{ type: "video", url: "https://cdn.example.com/v.mp4", thumbnail_url: null }],
      analytics: {} as never,
      country_code: "VN",
      category: "beauty",
      verified_domains: ["shopmypham.vn"],
      first_seen_at: "2026-12-01T00:00:00Z",
      last_seen_at: "2026-12-02T00:00:00Z",
      providers: ["meta_official"],
      creative_media_types: ["video"],
      ready_to_scale_eligible: true,
      weekly_breakout_eligible: false,
    });
    vi.spyOn(customerApi, "suggestBenchmarks").mockResolvedValue({
      geographic_scope: "country:VN",
      currency: "VND",
      platform: "meta",
      publisher_platform: "facebook",
      industry: "beauty",
      objective: "messages",
      benchmarks: {},
      benchmark_fingerprint: "fp-empty",
      disclaimer: "No invented benchmarks",
    });

    const aiImageSpy = vi.spyOn(customerApi, "searchImage");
    const searchAdsSpy = vi.spyOn(customerApi, "searchAds");

    render(<PlannerWorkspace />);

    await waitFor(() => {
      expect(screen.getByText(/Tham chiếu từ ADS Detail/i)).toBeInTheDocument();
      expect(screen.getByDisplayValue("beauty")).toBeInTheDocument();
    });

    expect(screen.getAllByText(/CVR = Conversations \/ Reach/i).length).toBeGreaterThan(0);

    // Change target from 200 to 400 -> Total budget doubles instantly to 3.000.000 VND without network calls
    const targetInput = screen.getByLabelText(/Kết quả mong muốn/i);
    fireEvent.change(targetInput, { target: { value: "400" } });

    expect(screen.getAllByText(/3\.000\.000 VND/).length).toBeGreaterThan(0);
    expect(aiImageSpy).not.toHaveBeenCalled();
    expect(searchAdsSpy).not.toHaveBeenCalled();
  });
});

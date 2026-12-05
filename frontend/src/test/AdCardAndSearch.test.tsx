import React from "react";
import { describe, expect, it, vi, beforeEach } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { AdSourceFacts } from "@/components/ads/AdSourceFacts";
import { AudienceDelivery, deliveryRows } from "@/components/ads/AudienceIntelligence";
import { AdDetailEstimateOverview } from "@/components/ads/AdDetailEstimateOverview";
import { AdDetailEstimateDetailPanel } from "@/components/ads/AdDetailEstimateDetailPanel";
import { AdCard } from "@/components/ads/AdCard";
import { AdCardV2 } from "@/components/ads/AdCardV2";
import { SearchWorkspace } from "@/components/search/SearchWorkspace";
import * as AuthContext from "@/context/AuthContext";
import { customerApi, ApiClientError } from "@/lib/api";
import type { LocalSearchAd } from "@/types/api";

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const emptyMetric = (unit = "currency") => ({
  value: null,
  lower_bound: null,
  upper_bound: null,
  scenarios: null,
  status: "INSUFFICIENT_DATA" as const,
  classification: null,
  reason_codes: ["analytics_missing_expired_or_incompatible"],
  unit,
  currency: null,
  evidence_references: [],
  methodology: null,
  expires_at: null,
});

function makeAd(overrides: Partial<LocalSearchAd> = {}): LocalSearchAd {
  return {
    advertisement_id: "00000000-0000-0000-0000-000000000001",
    provider: "toolzerhub",
    platform: "meta",
    library_id: "9988776655",
    page_name: "Shop Thời Trang Test",
    page_url: "https://www.facebook.com/shoptest",
    title: "Áo khoác gió chống nước",
    body: "Mẫu mới thu đông, miễn phí giao hàng",
    cta_text: "Gửi tin nhắn",
    message_destination_app: "whatsapp",
    messaging_destinations: ["whatsapp", "instagram_direct"],
    landing_url: "https://shop.test.vn/ao-khoac",
    status: "active",
    publisher_platforms: [
      "facebook",
      "instagram",
      "whatsapp",
      "messenger",
      "threads",
      "audience_network",
    ],
    media: [
      {
        type: "video",
        url: "https://video.xx.fbcdn.net/v/test.mp4",
        thumbnail_url: "https://scontent.xx.fbcdn.net/thumb.jpg",
      },
      {
        type: "image",
        url: "https://scontent.xx.fbcdn.net/img.jpg",
      },
    ],
    analytics: {
      contract_version: "ads-intelligence-v1.0",
      estimated_metrics: {
        estimated_total_spend: emptyMetric("currency"),
        estimated_daily_spend: emptyMetric("currency_per_day"),
        estimated_impressions: emptyMetric("impressions"),
        estimated_reach: emptyMetric("people"),
        estimated_frequency: emptyMetric("ratio"),
      },
      cost_metrics: {
        estimated_cpm: emptyMetric("currency_per_1000_impressions"),
        estimated_cost_per_reach: emptyMetric("currency_per_person"),
        estimated_cost_per_1000_reach: emptyMetric("currency_per_1000_people"),
        estimated_cpc: emptyMetric("currency_per_click"),
        estimated_cost_per_conversation: emptyMetric("currency_per_conversation"),
      },
      performance_metrics: {
        estimated_ctr: emptyMetric("fraction"),
        estimated_clicks: emptyMetric("clicks"),
        estimated_conversations: emptyMetric("conversations"),
        estimated_conversation_rate: emptyMetric("fraction"),
      },
      budget_projection: {
        projected_budget: emptyMetric("currency"),
        disclaimer: "Simulated budget",
      },
      burst_index: emptyMetric("score_0_100"),
      scaling_score: emptyMetric("score_0_100"),
      duplicate_statistics: {
        duplicate_count: 2,
        similar_creative_count: 4,
        classification: "similar_creative",
        status: "AVAILABLE",
        scope_note: "Observed local only",
      },
      data_quality: "INSUFFICIENT_DATA",
      evidence: [],
      calculation_methodology: [],
      limitations: [],
    },
    verified_domains: ["test.vn"],
    first_seen_at: "2026-12-01T00:00:00Z",
    last_seen_at: "2026-12-02T00:00:00Z",
    providers: ["toolzerhub"],
    creative_media_types: ["video", "image"],
    ready_to_scale_eligible: false,
    weekly_breakout_eligible: false,
    similar_creative_count: 4,
    running_days: 5,
    ...overrides,
  };
}

describe("TASK 17 Customer Dashboard Core Components", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("renders single AdCard with all 6 platform badges, distinct CTA destination, manual video play, null fallback, and mandatory TASK 04.4 buttons", async () => {
    const ad = makeAd();
    const resolveSpy = vi
      .spyOn(customerApi, "resolveAdDownload")
      .mockRejectedValueOnce(new ApiClientError(422, "DOWNLOAD_UNAVAILABLE", "Chưa có CDN hợp lệ"));

    render(<AdCard ad={ad} />);

    // All 6 Meta platforms displayed clearly on ONE card + distinct CTA app badge
    expect(screen.getByText("Facebook")).toBeInTheDocument();
    expect(screen.getByText("Instagram")).toBeInTheDocument();
    expect(screen.getByText("WhatsApp")).toBeInTheDocument();
    expect(screen.getByText("Messenger")).toBeInTheDocument();
    expect(screen.getByText("Threads")).toBeInTheDocument();
    expect(screen.getByText("Audience Network")).toBeInTheDocument();
    expect(screen.getByText("CTA → WhatsApp")).toBeInTheDocument();
    expect(screen.getByText("CTA → Instagram Direct")).toBeInTheDocument();

    expect(screen.queryByText("Chi tiêu mô phỏng")).toBeNull();
    expect(screen.queryByText("Chưa đủ dữ liệu")).toBeNull();

    // No autoplay <video> on initial render; requires explicit click
    expect(document.querySelector("video")).toBeNull();
    expect(screen.getByRole("button", { name: /Phát video/i })).toBeInTheDocument();

    // All mandatory TASK 04.4 buttons present
    expect(screen.getByRole("button", { name: /Tải video/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Tải ảnh/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Sao chép Library ID/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Tìm quảng cáo tương tự/i })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Phân tích quảng cáo/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Lưu quảng cáo/i })).toBeInTheDocument();

    // Unavailable download feedback renders typed error cleanly
    fireEvent.click(screen.getByRole("button", { name: /Tải video/i }));
    await waitFor(() => {
      expect(resolveSpy).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/Chưa có CDN hợp lệ/i)).toBeInTheDocument();
      expect(screen.queryByText(/DOWNLOAD_UNAVAILABLE/i)).not.toBeInTheDocument();
    });
  });

  it("keeps All platforms default and only executes keyword search on explicit submit", async () => {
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
      tenant: null,
      subscription: null,
      usage: null,
      login: vi.fn(),
      register: vi.fn(),
      logout: vi.fn(),
      refreshWorkspace: vi.fn(),
    });

    const libSpy = vi.spyOn(customerApi, "getDiscoveryFeed").mockResolvedValue({
      tab: "all",
      seed: "seed-initial-01",
      items: [],
      returned_count: 0,
      page_size: 20,
      has_more: false,
      next_cursor: null,
      data_source: "local",
      upstream_attempted: false,
      upstream_status: "not_attempted",
      freshness_status: "fresh",
      coverage_status: "empty",
      last_observed_at: "2026-12-02T00:00:00Z",
      excluded_count: 0,
      diversity_enabled: true,
      disclaimer: "Khám phá ngẫu nhiên thông minh từ kho quảng cáo công khai dùng chung.",
    });

    const searchSpy = vi.spyOn(customerApi, "searchAds").mockResolvedValue({
      items: [makeAd()],
      returned_count: 1,
      has_more: false,
      next_cursor: null,
      search_mode: "local_only",
      data_source: "local",
      freshness_status: "fresh",
      coverage_status: "partial_observed",
      last_observed_at: "2026-12-02T00:00:00Z",
      freshness: { status: "fresh", note: "Fresh", last_observed_at: "2026-12-02T00:00:00Z" },
      coverage: { status: "partial_observed", scope_description: "Local", disclaimer: "Local scope" },
    });
    vi.spyOn(customerApi, "recordHistory").mockResolvedValue({});

    render(<SearchWorkspace />);

    await waitFor(() => expect(libSpy).toHaveBeenCalledTimes(1));
    expect(searchSpy).not.toHaveBeenCalled();

    // Typing keystrokes MUST NOT invoke searchAds
    const input = screen.getByPlaceholderText(/Nhập từ khóa sản phẩm/i);
    fireEvent.change(input, { target: { value: "Dép nam" } });
    expect(searchSpy).not.toHaveBeenCalled();

    // Explicit submit fires searchAds with default empty publisher_platforms (All platforms)
    fireEvent.click(screen.getByRole("button", { name: /^Tìm kiếm$/i }));
    await waitFor(() => {
      expect(searchSpy).toHaveBeenCalledTimes(1);
    });
    expect(searchSpy.mock.calls[0][0].keyword).toBe("Dép nam");
    expect(searchSpy.mock.calls[0][0].filters?.publisher_platforms).toEqual([]);
    await waitFor(() => expect(customerApi.recordHistory).toHaveBeenCalledWith(
      expect.objectContaining({ status: "completed", keyword: "Dép nam" }),
    ));
    expect(screen.queryByText(/Không thể tải dữ liệu thư viện quảng cáo/i)).toBeNull();
  });

  it("distinguishes CDN browser load failure from missing source media on AdCard", () => {
    const adWithImg = makeAd({
      media: [{ type: "image", url: "https://scontent.xx.fbcdn.net/broken.jpg" }],
      creative_media_types: ["image"],
    });
    const { unmount } = render(<AdCard ad={adWithImg} />);
    const img = screen.getByRole("img");
    fireEvent.error(img);
    expect(screen.getByText(/URL CDN đã hết hạn hoặc trình duyệt không tải được trực tiếp/i)).toBeInTheDocument();
    unmount();

    const adWithoutMedia = makeAd({ media: [], creative_media_types: [] });
    render(<AdCard ad={adWithoutMedia} />);
    expect(screen.getByText(/Nguồn không cung cấp media/i)).toBeInTheDocument();
  });

  it("keeps a video playable when its thumbnail fails", () => {
    render(<AdCardV2 ad={makeAd()} />);
    fireEvent.error(screen.getByRole("img"));
    expect(screen.getByText("Không tải được ảnh xem trước")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Phát video" }));
    expect(document.querySelector("video")).toHaveAttribute("src", "https://video.xx.fbcdn.net/v/test.mp4");
  });

  it("uses an available source image after an invalid URL and resolves loading", () => {
    render(<AdCardV2 ad={makeAd({ media: [
      { type: "image", url: "javascript:invalid" },
      { type: "image", url: "https://scontent.xx.fbcdn.net/img.jpg" },
    ] })} />);
    const image = screen.getByRole("img");
    expect(image).toHaveAttribute("src", "https://scontent.xx.fbcdn.net/img.jpg");
    expect(screen.getByRole("status", { name: "Đang tải media" })).toBeInTheDocument();
    fireEvent.load(image);
    expect(screen.queryByRole("status", { name: "Đang tải media" })).toBeNull();
    fireEvent.error(image);
    expect(screen.getByText(/URL CDN đã hết hạn/)).toBeInTheDocument();
  });

  it("does not invent an image when the source has no media", () => {
    render(<AdCardV2 ad={makeAd({ media: [], creative_media_types: [] })} />);
    expect(screen.getByText("Nguồn không cung cấp media")).toBeInTheDocument();
    expect(document.querySelector("img, video")).toBeNull();
    expect(screen.queryByRole("button", { name: /Tải ảnh|Tải thumbnail/ })).toBeNull();
  });
});


it("renders reported UK zero, preserves missing demographic cells, and labels potential audience", () => {
  const ad = makeAd({ uk_total_reach: 0, eu_total_reach: 31, estimated_audience_size: { lower: 400, upper: 800 },
    age_country_gender_reach_breakdown: { PL: [{ age_range: "25-34", male: 4, female: null, unknown: 0 }] } });
  expect(deliveryRows(ad)).toEqual([{ country: "PL", age: "25-34", gender: "male", reach: 4 },
    { country: "PL", age: "25-34", gender: "unknown", reach: 0 }]);
  render(<><AdSourceFacts ad={ad}/><AudienceDelivery ad={ad}/></>);
  expect(screen.getByText("UK Total Reach").nextElementSibling).toHaveTextContent("0");
  expect(screen.getByText("EU Total Reach").nextElementSibling).toHaveTextContent("31");
  expect(screen.getByText("Quy mô đối tượng tiềm năng")).toBeInTheDocument();
});

it("normalizes Meta GB cells to UK and does not relabel EU cells as UK", () => {
  const gb = makeAd({
    age_country_gender_reach_breakdown: [
      { country: "GB", age_range: "25-34", gender: "male", reach: 2 },
    ],
  });
  expect(deliveryRows(gb)).toEqual([
    { country: "UK", age: "25-34", gender: "male", reach: 2 },
  ]);

  const ad = makeAd({
    eu_total_reach: 31,
    uk_total_reach: 6,
    age_country_gender_reach_breakdown: {
      PL: [{ age_range: "25-34", male: 4, female: null, unknown: 0 }],
    },
    regional_audience: [
      {
        scope: "EU",
        total_reach: 31,
        age_country_gender_reach_breakdown: {
          PL: [{ age_range: "25-34", male: 4, female: null, unknown: 0 }],
        },
      },
      { scope: "UK", total_reach: 6 },
    ],
  });
  render(<AudienceDelivery ad={ad} />);
  expect(screen.getAllByText("PL").length).toBeGreaterThan(0);

  fireEvent.change(
    screen.getByLabelText("Phạm vi bảng và biểu đồ nhân khẩu học"),
    { target: { value: "UK" } },
  );
  expect(screen.queryAllByText("PL")).toHaveLength(0);
  expect(
    screen.getByText(/Nguồn chưa cung cấp bảng Reach theo tổ hợp quốc gia/i),
  ).toBeInTheDocument();
});

it("prefers source EU/UK reach over the estimated reach on the ad card overview", () => {
  const ad = makeAd({ eu_total_reach: 39, uk_total_reach: 6 });
  render(<AdDetailEstimateOverview ad={ad} compact />);
  expect(screen.getByText("Reach do nguồn công bố")).toBeInTheDocument();
  expect(screen.getByText("EU 39 · UK 6")).toBeInTheDocument();

  const zero = makeAd({ eu_total_reach: 31, uk_total_reach: 0 });
  render(<AdDetailEstimateOverview ad={zero} compact />);
  expect(screen.getByText("EU 31 · UK 0")).toBeInTheDocument();
});

it("renders the three backend spend values on detail without planner controls or methodology", () => {
  const ad = makeAd();
  ad.analytics.estimated_metrics.estimated_total_spend = {
    ...ad.analytics.estimated_metrics.estimated_total_spend,
    unit: "currency", currency: "VND", status: "AVAILABLE", calculation_mode: "ESTIMATED",
    value: "200000", lower_bound: "125000", upper_bound: "350000",
    scenarios: { low: "125000", base: "200000", high: "350000" },
    classification: "TOOLNET_ESTIMATED", methodology: "internal_formula_v3",
  };
  const { container } = render(<><AdDetailEstimateOverview ad={ad} /><AdDetailEstimateDetailPanel ad={ad} /></>);
  for (const label of ["Thấp", "Cơ sở", "Cao", "125.000 VND", "200.000 VND", "350.000 VND"]) {
    expect(screen.getAllByText(label).length).toBeGreaterThan(0);
  }
  expect(container.querySelector("form, input")).toBeNull();
  expect(container.textContent).not.toContain("internal_formula_v3");
});

it("shows an open published spend range and keeps all four reach scopes distinct", () => {
  const ad = makeAd({ spend_max: "100", currency: "EUR", eu_total_reach: 30, uk_total_reach: 0 });
  render(<AdDetailEstimateOverview ad={ad} />);
  expect(screen.getByText("Tối đa 100 EUR")).toBeInTheDocument();
  expect(screen.getByText("EU 30 · UK 0")).toBeInTheDocument();
  expect(screen.queryByText("Tiếp cận ước tính")).toBeNull();
});

it("displays the same simulated amounts on cards and detail and discloses assumptions only in the detail dialog", async () => {
  const ad = makeAd({ eu_total_reach: 21, spend_min: "15", currency: "EUR" });
  const levels = { low: 1, base: 2, high: 3 };
  const projection: NonNullable<LocalSearchAd["predictive"]> = {
    mode: "SCENARIO", estimation_method: "delivery_scenario_v1", confidence_level: "low",
    calculated_at: "2026-12-05T10:00:00Z", assumptions: ["Kỳ mô phỏng một ngày"],
    currency: "USD", benchmark_source: { cpm: "Giả định minh họa" },
    parameters: { daily_impressions: { low: 500, base: 1000, high: 2000 }, frequency: levels, cpm: levels, currency: "USD" },
    estimated_spend_min: 1, estimated_spend_base: 4, estimated_spend_max: 12,
    estimated_reach_min: 100, estimated_reach_base: 500, estimated_reach_max: 2000,
    burst_index: null, scaling_score: null,
  };
  ad.predictive = projection;
  const request = vi.spyOn(customerApi, "calculateDeliveryScenario");
  for (const Card of [AdCard, AdCardV2]) {
    const card = render(<Card ad={ad} />);
    expect(screen.getByRole("heading", { name: "Ước tính hiệu suất" })).toBeVisible();
    expect(screen.getByText("Chi tiêu", { selector: "dt" })).toBeVisible();
    expect(screen.getByText("Tiếp cận", { selector: "dt" })).toBeVisible();
    expect(screen.getByText("Ước tính theo giả định, chưa được kiểm chứng.")).toBeVisible();
    expect(screen.getByText("Chi tiêu do nguồn công bố")).toBeVisible();
    expect(screen.getByText("4", { selector: "strong" })).toBeVisible();
    expect(screen.getByText("1 – 12")).toBeVisible();
    expect(screen.getByText("100 – 2.000")).toBeVisible();
    expect(screen.queryByText("Burst Index")).toBeNull();
    expect(screen.queryByText("Scaling Score")).toBeNull();
    expect(screen.queryByText("Kỳ mô phỏng một ngày")).toBeNull();
    expect(screen.queryByRole("button", { name: "Thông tin về ước tính hiệu suất" })).toBeNull();
    card.unmount();
  }
  const view = render(<><AdDetailEstimateOverview ad={ad} /><AdDetailEstimateDetailPanel ad={ad} /></>);
  expect(screen.getByText("Chi tiêu", { selector: "dt" })).toBeVisible();
  expect(screen.getByText("Tiếp cận", { selector: "dt" })).toBeVisible();
  expect(screen.getByText("Ước tính theo giả định, chưa được kiểm chứng.")).toBeVisible();
  expect(screen.getByText("4", { selector: "strong" })).toBeVisible();
  expect(screen.getByText("500", { selector: "strong" })).toBeVisible();
  expect(view.container.querySelector("form, input, table, details")).toBeNull();
  const info = screen.getByRole("button", { name: "Thông tin về ước tính hiệu suất" });
  fireEvent.click(info);
  expect(await screen.findByRole("dialog", { name: "Cách ước tính hiệu suất" })).toBeVisible();
  expect(screen.getByText("Kỳ mô phỏng một ngày")).toBeVisible();
  expect(screen.getByText("Giả định minh họa")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Đóng" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await waitFor(() => expect(info).toHaveFocus());
  expect(request).not.toHaveBeenCalled();
  request.mockRestore();
});

it("preserves observed zeros and never counts similar creatives as verified duplicates", () => {
  const ad = makeAd({ running_days: 0, duplicate_count: null, similar_creative_count: 9, burst_index: 0, scaling_score: null });
  const duplicates = ad.analytics.duplicate_statistics;
  ad.analytics.duplicate_statistics = { ...duplicates, status: "INSUFFICIENT_DATA", duplicate_count: null };
  const view = render(<AdCardV2 ad={ad} />);
  expect(screen.getByText("Số ngày chạy").nextElementSibling).toHaveTextContent(/^0$/);
  expect(screen.getByText("Burst Index").nextElementSibling).toHaveTextContent(/^0$/);
  expect(screen.queryByText("Scaling Score")).toBeNull();
  expect(screen.queryByText("Bản trùng đã xác minh")).toBeNull();
  view.rerender(<AdCardV2 ad={{ ...ad, duplicate_count: 0 }} />);
  expect(screen.getByText("Bản trùng đã xác minh").nextElementSibling).toHaveTextContent(/^0$/);
});

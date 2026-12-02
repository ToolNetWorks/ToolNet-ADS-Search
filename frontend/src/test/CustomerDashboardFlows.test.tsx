import React from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import LoginPage from "@/app/login/page";
import { SearchWorkspace } from "@/components/search/SearchWorkspace";
import * as AuthContext from "@/context/AuthContext";
import { ApiClientError, customerApi, setStoredTokens } from "@/lib/api";

const mockPush = vi.fn();

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: mockPush }),
}));

vi.mock("next/link", () => ({
  default: ({ children, href, ...props }: { children: React.ReactNode; href: string }) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

const AUTHENTICATED_CONTEXT = {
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

describe("Customer Dashboard Flows & API Client", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    mockPush.mockReset();
    window.localStorage.clear();
  });

  it("blocks unauthenticated search submission without calling API", () => {
    vi.spyOn(AuthContext, "useAuth").mockReturnValue({
      ...AUTHENTICATED_CONTEXT,
      authenticated: false,
      user: null,
    });
    const searchSpy = vi.spyOn(customerApi, "searchAds");

    render(<SearchWorkspace />);
    fireEvent.click(screen.getByRole("button", { name: /^Tìm kiếm$/i }));

    expect(
      screen.getByText(/Đăng nhập để sử dụng kho dữ liệu ADS Intelligence/i),
    ).toBeInTheDocument();
    expect(searchSpy).not.toHaveBeenCalled();
  });

  it("validates missing image upload before calling searchImage and renders quota/duplicate errors", async () => {
    vi.spyOn(AuthContext, "useAuth").mockReturnValue(AUTHENTICATED_CONTEXT);
    vi.spyOn(customerApi, "browseLibrary").mockResolvedValue({
      tab: "all",
      tab_rule: "Local scope",
      search_response: {
        items: [],
        returned_count: 0,
        has_more: false,
        next_cursor: null,
        search_mode: "local_only",
        data_source: "local",
        freshness_status: "empty",
        coverage_status: "empty",
        last_observed_at: null,
        freshness: { status: "empty", note: "Empty", last_observed_at: null },
        coverage: { status: "empty", scope_description: "Local", disclaimer: "Local scope" },
      },
      items: [],
      returned_count: 0,
      has_more: false,
      next_cursor: null,
      applied_sort: "last_seen_at",
      sort_direction: "desc",
      disclaimer: "Local scope",
    });

    const imageSpy = vi
      .spyOn(customerApi, "searchImage")
      .mockRejectedValueOnce(
        new ApiClientError(409, "DUPLICATE_IDEMPOTENCY_KEY", "Request already processed"),
      );

    render(<SearchWorkspace />);
    await waitFor(() => expect(customerApi.browseLibrary).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: /Hình ảnh/i }));
    fireEvent.click(screen.getByRole("button", { name: /Nhận diện & Tìm ADS/i }));
    expect(screen.getByText(/Chọn ảnh sản phẩm/i)).toBeInTheDocument();
    expect(imageSpy).not.toHaveBeenCalled();

    const fileInput = document.querySelector('input[type="file"]') as HTMLInputElement;
    const pngFile = new File([new Uint8Array([137, 80, 78, 71])], "product.png", {
      type: "image/png",
    });
    fireEvent.change(fileInput, { target: { files: [pngFile] } });
    fireEvent.click(screen.getByRole("button", { name: /Nhận diện & Tìm ADS/i }));

    await waitFor(() => {
      expect(imageSpy).toHaveBeenCalledTimes(1);
      expect(screen.getByText(/DUPLICATE_IDEMPOTENCY_KEY/i)).toBeInTheDocument();
    });
  });

  it("supports multi-platform selection and match-all filter on keyword submit", async () => {
    vi.spyOn(AuthContext, "useAuth").mockReturnValue(AUTHENTICATED_CONTEXT);
    vi.spyOn(customerApi, "browseLibrary").mockResolvedValue({
      tab: "all",
      tab_rule: "Local scope",
      search_response: {
        items: [],
        returned_count: 0,
        has_more: false,
        next_cursor: null,
        search_mode: "local_only",
        data_source: "local",
        freshness_status: "empty",
        coverage_status: "empty",
        last_observed_at: null,
        freshness: { status: "empty", note: "Empty", last_observed_at: null },
        coverage: { status: "empty", scope_description: "Local", disclaimer: "Local scope" },
      },
      items: [],
      returned_count: 0,
      has_more: false,
      next_cursor: null,
      applied_sort: "last_seen_at",
      sort_direction: "desc",
      disclaimer: "Local scope",
    });
    const searchSpy = vi.spyOn(customerApi, "searchAds").mockResolvedValue({
      items: [],
      returned_count: 0,
      has_more: false,
      next_cursor: null,
      search_mode: "local_only",
      data_source: "local",
      freshness_status: "empty",
      coverage_status: "empty",
      last_observed_at: null,
      freshness: { status: "empty", note: "Empty", last_observed_at: null },
      coverage: { status: "empty", scope_description: "Local", disclaimer: "Local scope" },
    });
    vi.spyOn(customerApi, "recordHistory").mockResolvedValue({});

    render(<SearchWorkspace />);
    await waitFor(() => expect(customerApi.browseLibrary).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByRole("button", { name: /^Instagram$/i }));
    fireEvent.click(screen.getByRole("button", { name: /^WhatsApp$/i }));
    fireEvent.click(screen.getByLabelText(/Khớp tất cả nền tảng đã chọn/i));
    fireEvent.change(screen.getByPlaceholderText(/Nhập từ khóa sản phẩm/i), {
      target: { value: "Giày chạy bộ" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^Tìm kiếm$/i }));

    await waitFor(() => expect(searchSpy).toHaveBeenCalledTimes(1));
    expect(searchSpy.mock.calls[0][0].filters?.publisher_platforms).toEqual([
      "instagram",
      "whatsapp",
    ]);
    expect(searchSpy.mock.calls[0][0].filters?.publisher_platform_match_all).toBe(true);
  });

  it("renders typed error on failed login and navigates home on success", async () => {
    const loginMock = vi
      .fn()
      .mockRejectedValueOnce(
        new ApiClientError(401, "INVALID_CREDENTIALS", "Sai email hoặc mật khẩu."),
      )
      .mockResolvedValueOnce(undefined);
    vi.spyOn(AuthContext, "useAuth").mockReturnValue({
      ...AUTHENTICATED_CONTEXT,
      authenticated: false,
      user: null,
      login: loginMock,
    });

    const { container } = render(<LoginPage />);
    const emailInput = container.querySelector('input[type="email"]') as HTMLInputElement;
    const passwordInput = container.querySelector('input[type="password"]') as HTMLInputElement;

    fireEvent.change(emailInput, { target: { value: "  buyer@example.com " } });
    fireEvent.change(passwordInput, { target: { value: "WrongPass1!" } });
    fireEvent.click(screen.getByRole("button", { name: /^Đăng nhập$/i }));

    await waitFor(() => {
      expect(screen.getByText(/INVALID_CREDENTIALS/i)).toBeInTheDocument();
    });
    expect(mockPush).not.toHaveBeenCalled();

    fireEvent.change(passwordInput, { target: { value: "StrongPass123!" } });
    fireEvent.click(screen.getByRole("button", { name: /^Đăng nhập$/i }));

    await waitFor(() => {
      expect(loginMock).toHaveBeenNthCalledWith(2, "buyer@example.com", "StrongPass123!");
      expect(mockPush).toHaveBeenCalledWith("/");
    });
  });

  it("sends unique Idempotency-Key headers on searchImage, searchVideoFile, and searchVideoUrl", async () => {
    setStoredTokens({ accessToken: "acc-1", refreshToken: "ref-1" });
    const fetchMock = vi.fn().mockImplementation(async () =>
      new Response(JSON.stringify({}), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const file = new File([new Uint8Array([1, 2, 3])], "item.png", { type: "image/png" });
    await customerApi.searchImage(file, "VN");
    await customerApi.searchVideoFile(file, "VN");
    await customerApi.searchVideoUrl("https://www.instagram.com/reel/C0123456789/", "VN");

    expect(fetchMock).toHaveBeenCalledTimes(3);
    const keys = fetchMock.mock.calls.map((call) => {
      const init = call[1] as RequestInit;
      return new Headers(init.headers).get("Idempotency-Key");
    });
    expect(keys.every((k) => typeof k === "string" && k.length > 0)).toBe(true);
    expect(new Set(keys).size).toBe(3);
  });
});
